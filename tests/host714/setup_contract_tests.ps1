$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot '..\..\packaging\windows\vibe-speakers\Setup\Common.ps1')
$facts=[pscustomobject]@{Windows11X64=$true;CodeIntegrityOptions=1;VbsStatus=0;HvciRunning=$false;SecureBoot=1;AdminBootChecked=$true;TestSigning=$false;NoIntegrityChecks=$false;DriverConflicts=@();UsbIdentityConflicts=@()}
Require ((CompatibilityErrors $facts).Count -eq 0) 'A supported CI-enforced machine must not require HVCI to be enabled'
$facts.HvciRunning=$true;$facts.VbsStatus=2
Require ((CompatibilityErrors $facts).Count -eq 0) 'HVCI configuration rejected'
foreach($pair in @(@('CodeIntegrityOptions',0),@('CodeIntegrityOptions',3),@('TestSigning',$true),@('NoIntegrityChecks',$true),@('SecureBoot',-1),@('DriverConflicts',@('wrong signed package')), @('UsbIdentityConflicts',@('foreign device')))){
 $old=$facts.($pair[0]);$facts.($pair[0])=$pair[1]
 Require ((CompatibilityErrors $facts).Count -gt 0) ('Invalid setup accepted: '+$pair[0])
 $facts.($pair[0])=$old
}
$errors=$null;$tokens=$null
foreach($file in Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot '..\..\packaging\windows\vibe-speakers') -Filter '*.ps1' -Recurse){
 $null=[Management.Automation.Language.Parser]::ParseFile($file.FullName,[ref]$tokens,[ref]$errors)
 Require ($errors.Count -eq 0) ('PowerShell syntax: '+$file.Name+': '+($errors -join '; '))
}
Write-Output 'PASS actual setup compatibility policy and all product PowerShell syntax'
$transaction='{01234567-0123-4567-89AB-0123456789AB}'
$receipt='C:\Windows\Temp\VibeshineInstallerRecovery_11111111111111111111111111111111\vibe-boot.json'
$nextReceipt='C:\Windows\Temp\VibeshineInstallerRecovery_22222222222222222222222222222222\vibe-boot.json'
$owned=[pscustomobject]@{CreatedByVibeshine=$true;InstallRoot='C:\Program Files\Sunshine';Phase='Ready';InstallerCommitted=$false;InstallerTransaction=$transaction;InstallerBootReceipt=$receipt}
Require (OwnsInstallerTransaction $owned $owned.InstallRoot $transaction $receipt) 'Fresh MSI transaction not owned'
Require (!(OwnsInstallerTransaction $owned $owned.InstallRoot $transaction $nextReceipt)) 'A repair of the same MSI may not adopt a previous transaction'
Require (!(OwnsInstallerTransaction $owned $owned.InstallRoot $transaction '')) 'A missing receipt may not match an active transaction'
$owned.Phase='Installing'
Require (OwnsInstallerTransaction $owned $owned.InstallRoot $transaction $receipt) 'Interrupted driver staging must remain eligible for rollback'
$owned.Phase='Ready'
foreach($case in @(@('CreatedByVibeshine',$false),@('InstallRoot','C:\Foreign'),@('Phase','Removed'),@('InstallerCommitted',$true),@('InstallerCommitted','false'),@('InstallerTransaction','{11234567-0123-4567-89AB-0123456789AB}'))){
 $old=$owned.($case[0]);$owned.($case[0])=$case[1]
 Require (!(OwnsInstallerTransaction $owned 'C:\Program Files\Sunshine' $transaction $receipt)) ('Unsafe installer rollback accepted: '+$case[0])
 $owned.($case[0])=$old
}
$owned.PSObject.Properties.Remove('InstallerBootReceipt')
Require (!(OwnsInstallerTransaction $owned $owned.InstallRoot $transaction $receipt)) 'An incomplete legacy journal may not be adopted by a new transaction'

$wixPath=Join-Path $PSScriptRoot '..\..\packaging\windows\wix\custom_actions.wxs'
[xml]$wix=Get-Content -LiteralPath $wixPath -Raw
foreach($action in 'SetInstallVibeSpeakers','SetRollbackVibeSpeakers','SetCommitVibeSpeakers','SetDisableVibeSpeakers','SetRemoveVibeSpeakers'){
 $definition=$wix.SelectSingleNode("//*[local-name()='CustomAction' and @Id='$action']")
 Require ($definition.GetAttribute('BinaryKey') -ceq 'InstallRootGuard' -and $definition.GetAttribute('DllEntry') -ceq $action -and $definition.GetAttribute('Return') -ceq 'check') "MSI action $action must prepare its privileged command from the package"
}
Write-Output 'PASS actual MSI transaction ownership and all five package-owned entry points'
[xml]$sequence=Get-Content -LiteralPath (Join-Path $PSScriptRoot '..\..\packaging\windows\wix\patch_custom_actions.wxs') -Raw
$vibeActions=@($sequence.SelectNodes("//*[local-name()='Custom' and contains(@Action,'VibeSpeakers')]") | Where-Object { $_.Action -notin 'RestoreSavedVibeSpeakersSelection','DefaultVibeSpeakersSelection' })
Require ($vibeActions.Count -eq 11) 'Missing Vibe MSI execution conditions'
foreach($step in $vibeActions){
 Require ($step.InnerText.Contains('$(var.VibeSpeakersBundled)=1') -and !$step.InnerText.Contains('VIBE_SPEAKERS_BUNDLED')) 'A caller may not change whether Vibe actions are part of this build'
}
$guardPath=Join-Path $PSScriptRoot '..\..\packaging\windows\wix\vibe_setup_guard.ps1'
$guardAst=[Management.Automation.Language.Parser]::ParseFile($guardPath,[ref]$tokens,[ref]$errors)
Require ($errors.Count -eq 0) 'Embedded PowerShell policy syntax'
# Evaluate the actual handle and ACL policy only, never its MSI dispatch.
foreach($node in $guardAst.FindAll({param($n)
 $n -is [Management.Automation.Language.FunctionDefinitionAst] -or
 ($n -is [Management.Automation.Language.CommandAst] -and $n.GetCommandName() -eq 'Add-Type')
},$true)){. ([scriptblock]::Create($node.Extent.Text))}
foreach($case in @(
 @('O:BAG:BAD:(A;;FA;;;SY)(A;;FR;;;BU)',$false,$true),
 @('O:BUG:BAD:(A;;FR;;;BU)',$false,$false),
 @('O:BAG:BAD:(A;;0x40;;;AU)',$true,$false),
 @('O:BAG:BAD:(A;;0x4;;;AU)',$true,$true),
 @('O:BAG:BAD:(A;;0x4;;;AU)',$false,$false),
 @('O:BAG:BAD:(A;OICIIO;GW;;;BU)(A;;FR;;;BU)',$false,$true),
 @('O:BAG:BAD:(A;;WD;;;S-1-5-21-111-222-333-1001)',$false,$false),
 @('O:BAG:BA',$true,$false)
)){
 $allowed=$true
 try{AssertVibeAcl ([Security.AccessControl.RawSecurityDescriptor]::new($case[0])) $case[1]}catch{$allowed=$false}
 Require ($allowed -eq $case[2]) ('Unexpected ACL decision for '+$case[0])
}
$acl=[Security.AccessControl.DirectorySecurity]::new()
foreach($case in @(@('O:BAG:BAD:(A;;FA;;;SY)(A;;FR;;;BU)',$true),@('O:BAG:BAD:(A;;0x40;;;AU)',$false),@('O:BAG:BAD:(A;;GW;;;AU)',$false))){
 $acl.SetSecurityDescriptorSddlForm($case[0])
 $allowed=$true
 try{RequireSetupStateAcl $acl}catch{$allowed=$false}
 Require ($allowed -eq $case[1]) 'Unexpected journal/boot receipt ACL decision'
}
$pins=[Collections.Generic.List[IDisposable]]::new()
try{
 $programs=[Environment]::GetFolderPath('ProgramFiles')
 ProtectVibePath ([IO.Path]::GetPathRoot($programs)) $true $true
 ProtectVibePath $programs $true $false
}finally{foreach($pin in $pins){$pin.Dispose()}}
$sample=[IO.Path]::GetTempFileName()
try{
 $pin=[VibeSetupPin]::Open($sample,$false)
 try{
  $blocked=$false
  try{$writer=[IO.File]::Open($sample,'Open','Write','ReadWrite');$writer.Dispose()}catch [IO.IOException]{$blocked=$true}
  Require $blocked 'A protected read handle must prevent concurrent writes'
 }finally{$pin.Dispose()}
 $writer=[IO.File]::Open($sample,'Open','Write','ReadWrite');$writer.Dispose()
 $alias=$sample+'.hardlink'
 try{
  $null=New-Item -ItemType HardLink -Path $alias -Target $sample
  $blocked=$false
  try{$unexpected=[VibeSetupPin]::Open($sample,$false);$unexpected.Dispose()}catch [Management.Automation.MethodInvocationException]{$blocked=$_.Exception.InnerException -is [InvalidOperationException]}
  Require $blocked 'More than one payload file name must be rejected'
 }finally{if([IO.File]::Exists($alias)){[IO.File]::Delete($alias)}}
}finally{[IO.File]::Delete($sample)}
Write-Output 'PASS eight payload and three state ACL policies, native path pins, hardlinks and share protection through disposal'
# Run the actual empty-ID branch, with journal persistence replaced in memory.
$scriptFile=Join-Path $PSScriptRoot '..\..\packaging\windows\vibe-speakers\Setup\Invoke-AdminSetup.ps1'
$ast=[Management.Automation.Language.Parser]::ParseFile($scriptFile,[ref]$tokens,[ref]$errors)
$remove=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'RemoveOwned'},$true)
. ([scriptblock]::Create($remove.Extent.Text))
function CheckOwnership($state){}
function MarkRemoved($state){$state.Phase='Removed'}
foreach($attempt in @($false,$true,'false',$null)){
 $state=[pscustomobject]@{Phase='Installing';ControllerInstance=''}
 if($null -ne $attempt){$state|Add-Member NoteProperty RegistrationAttempted $attempt}
 $failed=$false
 try{RemoveOwned $state}catch{$failed=$true}
 $unregistered=$attempt -is [bool] -and !$attempt
 Require ($failed -eq !$unregistered -and ($state.Phase -eq 'Removed') -eq $unregistered) 'Only a proven pre-registration state may be marked removed without an ID'
}
Write-Output 'PASS unregistered and ambiguous controller journal states'
$now=[datetime]::UtcNow;$boot=$now.AddHours(-1).ToString('o')
$observation=[pscustomobject]@{Schema='vibe-speakers-installer-security/1';BootTime=$boot;ObservedUtc=$now.AddSeconds(-2).ToString('o');SecureBoot=$true;TestSigning=$false;NoIntegrityChecks=$false}
ValidateBootObservation $observation $boot 1 $now
foreach($case in @(@('Schema','other'),@('BootTime',$now.AddHours(-2).ToString('o')),@('ObservedUtc',$now.AddMinutes(-21).ToString('o')),@('ObservedUtc',$now.AddMinutes(1).ToString('o')),@('SecureBoot',$false),@('SecureBoot','true'),@('TestSigning',$true),@('TestSigning','false'),@('NoIntegrityChecks',$true))){
 $old=$observation.($case[0]);$observation.($case[0])=$case[1];$rejected=$false
 try{ValidateBootObservation $observation $boot 1 $now}catch{$rejected=$true}
 Require $rejected ('Invalid installer firmware observation accepted: '+$case[0]);$observation.($case[0])=$old
}
Write-Output 'PASS actual boot/age/firmware/type binding of installer security observations'

# Exercise the MSI entry point in Windows PowerShell without any device operations.
$testRoot=Join-Path ([IO.Path]::GetTempPath()) ('vibe-remove-test-'+[guid]::NewGuid().ToString('N'))
$user=Join-Path $testRoot 'users\S-1-5-21-111-222-333-1001'
$common=Join-Path $testRoot 'Common.ps1'
$helper=Join-Path $testRoot 'Invoke-AdminSetup.ps1'
$remover=Join-Path $testRoot 'Remove-Installed.ps1'
$log=Join-Path $testRoot 'removal.log'
try{
 $null=New-Item -ItemType Directory -Path $user -Force
 & {
  # Test only the no-work selection with journals in our unprivileged fixture.
  # The real protection functions are exercised separately above.
  function ProtectVibeFolders([string]$root){}
  function ProtectVibePath([string]$path,[bool]$directory,[bool]$ancestor){}
  $users=Split-Path $user;$journal=Join-Path $user 'setup.json';$ownedRoot='C:\Program Files\Vibe'
  try{
   Require (!(NeedsVibeRemoval $users $ownedRoot)) 'A missing journal must skip removal'
   foreach($case in @(@('Ready','C:\Other',$false),@('Removed',$ownedRoot,$false),@('Installing',$ownedRoot,$true),@('Ready',$ownedRoot,$true))){
    @{Schema='vibe-speakers-setup/1';UserSid=(Split-Path $user -Leaf);Phase=$case[0];InstallRoot=$case[1]}|ConvertTo-Json|Set-Content -LiteralPath $journal
    Require ((NeedsVibeRemoval $users $ownedRoot) -eq $case[2]) 'Unexpected MSI removal decision'
   }
  }finally{if([IO.File]::Exists($journal)){[IO.File]::Delete($journal)}}
 }
 Copy-Item -LiteralPath (Join-Path $PSScriptRoot '..\..\packaging\windows\vibe-speakers\Setup\Remove-Installed.ps1') -Destination $remover
 @'
$ErrorActionPreference='Stop'
function IsAdmin { return $true }
function Require([bool]$condition,[string]$message){if(!$condition){throw $message}}
function NoLinks([string]$path){}
function PackageRoot { return $PSScriptRoot }
function ReadState([string]$sid){[pscustomobject]@{Phase='Ready';InstallRoot=$PSScriptRoot}}
function Join-Path([string]$Path,[string]$ChildPath){
 if($ChildPath -eq 'VibeSpeakers\users'){return "$PSScriptRoot\users"}
 Microsoft.PowerShell.Management\Join-Path $Path $ChildPath
}
'@ | Set-Content -LiteralPath $common -Encoding ascii
 $windowsPowerShell=Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
 $guardTry=$guardAst.EndBlock.Statements[-1]
 $dispatch=$guardTry.Body.Statements[-2].Extent.Text
 $checkResult=$guardTry.Body.Statements[-1].Extent.Text
 $catchBody=$guardTry.CatchClauses[0].Body.Extent.Text
 foreach($expected in 0,1){
  $body=if($expected){'Write-Error "Controlled removal failure" -ErrorAction Continue; exit 1'}else{'return'}
  'param($Action,$TargetUserSid,[switch]$ConfirmSetup)',$body | Set-Content -LiteralPath $helper -Encoding ascii
  $oldPreference=$ErrorActionPreference
  try{
   $ErrorActionPreference='Continue'
   & $windowsPowerShell -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File $remover *> $log
   $code=$LASTEXITCODE
  }finally{$ErrorActionPreference=$oldPreference}
  Require ($code -eq $expected) "Removal entry point returned $code, expected $expected"
  if($expected){
   Require (Select-String -LiteralPath $log -Pattern 'Vibe Speakers removal failed' -Quiet) 'Removal error was not reported'
  }
  foreach($verb in 'Install','Remove'){
   $setupValue=[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($testRoot))
   $init='$ErrorActionPreference="Stop";$setup=[Text.Encoding]::Unicode.GetString([Convert]::FromBase64String("'+$setupValue+'"));$action="'+$verb+'"'
   $body=$init+[Environment]::NewLine+"try{$dispatch"+[Environment]::NewLine+$checkResult+"}catch"+$catchBody
   $encoded=[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($body))
   $oldPreference=$ErrorActionPreference
   try{
    $ErrorActionPreference='Continue'
    & $windowsPowerShell -NoProfile -NonInteractive -EncodedCommand $encoded *> $log
    $code=$LASTEXITCODE
   }finally{$ErrorActionPreference=$oldPreference}
   Require ($code -eq $expected) "Guard dispatch $verb returned $code, expected $expected"
   if($expected){Require (Select-String -LiteralPath $log -Pattern 'VIBE_SPEAKERS_WARNING' -Quiet) 'Guard warning missing'}
  }
 }
}finally{
 foreach($path in $log,$remover,$helper,$common,$user,(Split-Path $user),$testRoot){
  if(Test-Path -LiteralPath $path){Remove-Item -LiteralPath $path}
 }
}
Write-Output 'PASS five removal selection cases, MSI removal helper and encoded install/remove dispatch with success and failure'
