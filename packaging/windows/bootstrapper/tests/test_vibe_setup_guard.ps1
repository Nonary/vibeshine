# A metadata-only package. Call the five native formatter functions in-process
# with a test session. No MSI action or installation sequence is executed.
param([Parameter(Mandatory)][string]$GuardDll,[Parameter(Mandatory)][string]$WixBin)
$ErrorActionPreference='Stop'
$GuardDll=(Resolve-Path -LiteralPath $GuardDll).Path
$WixBin=(Resolve-Path -LiteralPath $WixBin).Path
$packaging=(Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
[xml]$actions=Get-Content -LiteralPath (Join-Path $packaging 'wix\custom_actions.wxs') -Raw
$names=@('Install','Commit','Rollback','Disable','Remove')
$nodes=@($actions.SelectSingleNode("//*[local-name()='Binary' and @Id='InstallRootGuard']").OuterXml)
foreach($name in $names){
 foreach($prefix in 'Set',''){
  $id=$prefix+$name+'VibeSpeakers'
  $nodes+=$actions.SelectSingleNode("//*[local-name()='CustomAction' and @Id='$id']").OuterXml
 }
}
$fixture=@"
<Wix xmlns="http://schemas.microsoft.com/wix/2006/wi">
 <Product Id="*" Name="Vibe metadata fixture" Manufacturer="Test" Language="1033" Version="1.0" UpgradeCode="{514C8EFB-E2F8-4C8B-9B59-037BCDCF2F23}">
  <Package InstallerVersion="500" Compressed="yes" Platform="x64"/>
  <Directory Id="TARGETDIR" Name="SourceDir"/>
  <Feature Id="Test" Title="Test" Level="1"/>
  $($nodes -join [Environment]::NewLine)
 </Product>
</Wix>
"@
$work=[IO.Directory]::CreateDirectory([IO.Path]::Combine([IO.Path]::GetTempPath(),('vibe-guard-'+[guid]::NewGuid().ToString('N')))).FullName
$wxs=[IO.Path]::Combine($work,'fixture.wxs');$obj=[IO.Path]::Combine($work,'fixture.wixobj');$msi=[IO.Path]::Combine($work,'fixture.msi')
try{
 [IO.File]::WriteAllText($wxs,$fixture)
 & (Join-Path $WixBin 'candle.exe') -nologo -arch x64 "-dBinDir=$([IO.Path]::GetDirectoryName($GuardDll))" -out $obj $wxs
 if($LASTEXITCODE){throw 'WiX candle failed'}
 & (Join-Path $WixBin 'light.exe') -nologo -sval -spdb -ext WixUtilExtension -out $msi $obj
 if($LASTEXITCODE){throw 'WiX light failed'}
 Add-Type -Path (Join-Path $WixBin 'Microsoft.Deployment.WindowsInstaller.dll')
 $imports=foreach($verb in $names){
  '[System.Runtime.InteropServices.DllImport(@"'+$GuardDll+'")] public static extern uint Set'+$verb+'VibeSpeakers(uint session);'
 }
 Add-Type -Name GuardExports -Namespace VibeSetupTest -MemberDefinition ($imports -join [Environment]::NewLine)
 $session=[Microsoft.Deployment.WindowsInstaller.Installer]::OpenPackage($msi,$true)
 try{
  $view=$session.Database.OpenView('SELECT `Data` FROM `Binary` WHERE `Name`=''InstallRootGuard''')
  try{
   $view.Execute();$record=$view.Fetch()
   try{
    $bytes=$record.GetStream(1);$sha=[Security.Cryptography.SHA256]::Create()
    try{$hash=[BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-','')}finally{$bytes.Dispose();$sha.Dispose()}
   }finally{$record.Dispose()}
  }finally{$view.Dispose()}
  if($hash -ne (Get-FileHash -LiteralPath $GuardDll -Algorithm SHA256).Hash){throw 'Embedded MSI binary mismatch'}
  $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
  $root="C:\Program Files\Vibe's [7.1.4]\"
  $boot='C:\Windows\Temp\VibeshineInstallerRecovery_11111111111111111111111111111111\vibe-boot.json'
  $session['INSTALL_ROOT']=$root;$session['VIBE_SETUP_USER_SID']=$sid;$session['VIBE_SETUP_BOOT_RECEIPT']=$boot
  foreach($verb in $names){
   $id=$verb+'VibeSpeakers';$setter='Set'+$id
   $query="SELECT ``Type``,``Source``,``Target`` FROM ``CustomAction`` WHERE ``Action``='$setter'"
   $view=$session.Database.OpenView($query)
   try{
    $view.Execute();$record=$view.Fetch()
    try{if($record.GetInteger(1) -ne 1 -or $record.GetString(2) -cne 'InstallRootGuard' -or $record.GetString(3) -cne $setter){throw "Wrong MSI formatter $setter"}}
    finally{$record.Dispose()}
   }finally{$view.Dispose()}
   $view=$session.Database.OpenView($query.Replace($setter,$id))
   try{
    $view.Execute();$record=$view.Fetch()
    try{
     $type=$record.GetInteger(1)
     if(!($type -band 1024) -or !($type -band 2048) -or $record.GetString(2) -cne 'WixCA' -or $record.GetString(3) -cne 'WixQuietExec64'){throw "Wrong deferred MSI action $id"}
    }finally{$record.Dispose()}
   }finally{$view.Dispose()}
   if([VibeSetupTest.GuardExports]::$setter($session.Handle.ToInt32()) -ne 0){throw "Native formatter failed for $id"}
   $command=$session[$id]
   $prefix='"'+[IO.Path]::Combine([Environment]::SystemDirectory,'WindowsPowerShell\v1.0\powershell.exe')+'" -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -EncodedCommand '
   if(!$command.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase) -or $command.Length -ge 32767){throw 'Unexpected privileged command line'}
   $script=[Text.Encoding]::Unicode.GetString([Convert]::FromBase64String($command.Substring($prefix.Length)))
   $errors=$null;$tokens=$null;$ast=[Management.Automation.Language.Parser]::ParseInput($script,[ref]$tokens,[ref]$errors)
   if($errors.Count){throw 'Generated PowerShell syntax'}
   # Decode only the six leading data assignments. No policy or helper runs.
   foreach($statement in $ast.EndBlock.Statements[0..5]){
    if($statement -isnot [Management.Automation.Language.AssignmentStatementAst]){throw 'MSI arguments must be data assignments'}
    . ([scriptblock]::Create($statement.Extent.Text))
   }
   $intended=if($verb -eq 'Disable'){'Remove'}else{$verb}
   if($action -cne $intended -or $account -cne $sid -or $receipt -cne $boot -or $installRoot -cne $root -or $transaction -cne $session['ProductCode']){throw "Data round trip failed for $id"}
   if($expected.Count -ne 5){throw 'Incomplete MSI source manifest'}
   foreach($name in $expected.Keys){
    $path=[IO.Path]::Combine($packaging,'vibe-speakers\Setup',$name)
    if((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ine $expected[$name]){throw "Guard source hash mismatch for $name"}
   }
  }
  Write-Output "PASS embedded MSI guard SHA256 $hash, 10 action rows, 5 formatter calls, exact argument and source-hash round trips"
 }finally{$session.Dispose()}
}finally{
 foreach($file in $wxs,$obj,$msi){if([IO.File]::Exists($file)){[IO.File]::Delete($file)}}
 [IO.Directory]::Delete($work)
}
