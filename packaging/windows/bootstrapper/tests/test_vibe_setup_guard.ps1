# A metadata-only package. Call the five native formatter functions in-process
# with a test session. No MSI action or installation sequence is executed.
param([Parameter(Mandatory)][string]$GuardDll,[Parameter(Mandatory)][string]$WixBin,[string]$MsiPath,[string]$Stage,[string]$SignedPe)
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
$work=[IO.Directory]::CreateDirectory([IO.Path]::Combine([IO.Path]::GetTempPath(),('vibe-guard-'+[guid]::NewGuid().ToString('N')))).FullName
$manifest=[IO.Path]::Combine($work,'payload.txt')
$payloadNode=$actions.SelectSingleNode("//*[local-name()='Binary' and @Id='VibeGuardPayload']")
$payloadNode.SetAttribute('SourceFile',$manifest)
$nodes+=$payloadNode.OuterXml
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
$wxs=[IO.Path]::Combine($work,'fixture.wxs');$obj=[IO.Path]::Combine($work,'fixture.wixobj');$msi=[IO.Path]::Combine($work,'fixture.msi')
try{
 if($Stage){& (Join-Path $packaging 'wix\write_vibe_payload_identity.ps1') -Stage $Stage -Destination $manifest}
 elseif($MsiPath){throw 'The final MSI comparison requires its staged components'}
 else{[IO.File]::WriteAllText($manifest,((0..5|ForEach-Object {([string]$_)*64}) -join ' '))}
 $identity=[IO.File]::ReadAllText($manifest)
 $package=$MsiPath
 if(!$package){
  [IO.File]::WriteAllText($wxs,$fixture)
  & (Join-Path $WixBin 'candle.exe') -nologo -arch x64 "-dBinDir=$([IO.Path]::GetDirectoryName($GuardDll))" -out $obj $wxs
  if($LASTEXITCODE){throw 'WiX candle failed'}
  & (Join-Path $WixBin 'light.exe') -nologo -sval -spdb -ext WixUtilExtension -out $msi $obj
  if($LASTEXITCODE){throw 'WiX light failed'}
  $package=$msi
 }
 Add-Type -Path (Join-Path $WixBin 'Microsoft.Deployment.WindowsInstaller.dll')
 $imports=foreach($verb in $names){
  '[System.Runtime.InteropServices.DllImport(@"'+$GuardDll+'")] public static extern uint Set'+$verb+'VibeSpeakers(uint session);'
 }
 Add-Type -Name GuardExports -Namespace VibeSetupTest -MemberDefinition ($imports -join [Environment]::NewLine)
 $session=[Microsoft.Deployment.WindowsInstaller.Installer]::OpenPackage($package,$true)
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
  $root="C:\Program Files\Vibe's [7.1.4]\"+('custom-folder\'*15)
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
   $prefix='"'+[IO.Path]::Combine([Environment]::SystemDirectory,'WindowsPowerShell\v1.0\powershell.exe')+'" -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -Command ". ([ScriptBlock]::Create([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('''
   $suffix='''))))"'
   if(!$command.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase) -or !$command.EndsWith($suffix) -or $command.Length -ge 32767){throw 'Unexpected privileged command line'}
   $script=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($command.Substring($prefix.Length,$command.Length-$prefix.Length-$suffix.Length)))
   if(!$script.Contains($identity)){throw 'Command does not use the six immutable package digests'}
   $errors=$null;$tokens=$null;$ast=[Management.Automation.Language.Parser]::ParseInput($script,[ref]$tokens,[ref]$errors)
   if($errors.Count){throw 'Generated PowerShell syntax'}
   if($verb -eq 'Install'){
    if([IO.Directory]::Exists($root)){throw 'The read-only negative fixture needs an absent target folder'}
    $exe=[IO.Path]::Combine([Environment]::SystemDirectory,'WindowsPowerShell\v1.0\powershell.exe')
    $start=[Diagnostics.ProcessStartInfo]::new($exe,$command.Substring($exe.Length+3))
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true;$start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    $child=[Diagnostics.Process]::Start($start)
    try{
     $stdout=$child.StandardOutput.ReadToEndAsync();$stderr=$child.StandardError.ReadToEndAsync()
     if(!$child.WaitForExit(30000)){$child.Kill();throw 'Missing-target guard fixture timed out'}
     if($child.ExitCode -ne 1 -or $stdout.Result -notmatch 'VIBE_SPEAKERS_WARNING:.*Open'){throw ('Absent target did not stop the package-owned command before script dispatch: '+$stdout.Result+$stderr.Result)}
    }finally{$child.Dispose()}
    if($SignedPe){
     $function=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'AssertVibeExecutable'},$true)
     . ([scriptblock]::Create($function.Extent.Text))
     if(!('VibePeIdentity' -as [type])){Add-Type -Path (Join-Path $packaging 'wix\vibe_pe_identity.cs')}
     $sample=[IO.File]::OpenRead($SignedPe)
     try{
      $raw=(Get-FileHash -LiteralPath $SignedPe).Hash;$image=[VibePeIdentity]::Digest($sample.SafeFileHandle)
      AssertVibeExecutable $SignedPe $sample.SafeFileHandle $raw ('0'*64)
      AssertVibeExecutable $SignedPe $sample.SafeFileHandle ('0'*64) $image
      $failed=$false
      try{AssertVibeExecutable $SignedPe $sample.SafeFileHandle ('0'*64) ('0'*64)}catch{$failed=$true}
      if(!$failed){throw 'A trusted signer alone must never authorize another executable'}
     }finally{$sample.Dispose()}
    }
   }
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
  [xml]$sequence=Get-Content -LiteralPath (Join-Path $packaging 'wix\patch_custom_actions.wxs') -Raw
  $evaluated=0
  foreach($bundled in '0','1'){
   foreach($publicOverride in '0','1'){
    $session['VIBE_SPEAKERS_BUNDLED']=$publicOverride
    foreach($case in @(@('1','','',@('Install','Rollback','Commit')),@('0','','',@('Disable')),@('0','ALL','',@('Remove')),@('0','ALL','old-product',@()))){
     $session['INSTALL_VIBE_SPEAKERS']=$case[0];$session['REMOVE']=$case[1];$session['UPGRADINGPRODUCTCODE']=$case[2]
     foreach($verb in $names){
      $id=$verb+'VibeSpeakers'
      $authored=$sequence.SelectSingleNode("//*[local-name()='Custom' and @Action='$id']").InnerText
      $condition=$authored.Replace('$(var.VibeSpeakersBundled)',$bundled)
      $want=$bundled -eq '1' -and $verb -in $case[3]
      if($session.EvaluateCondition($condition) -ne $want){throw "Unexpected $id decision for $condition"}
      $evaluated++
     }
    }
   }
  }
  Write-Output "PASS $evaluated native MSI conditions for both package capabilities, opt-out, rollback and upgrade removal"
  Write-Output "PASS embedded MSI guard SHA256 $hash, 10 action rows, 5 formatter calls, exact argument, staged payload and source hashes; package command rejected nonexistent target"
  if($SignedPe){Write-Output 'PASS exact bytes, Windows image identity with a valid embedded signature, rejection of a different image'}
 }finally{$session.Dispose()}
}finally{
 foreach($file in $wxs,$obj,$msi,$manifest){if([IO.File]::Exists($file)){[IO.File]::Delete($file)}}
 [IO.Directory]::Delete($work)
}
