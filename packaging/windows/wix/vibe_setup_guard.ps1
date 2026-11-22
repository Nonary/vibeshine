# Embedded in the MSI guard. No code is loaded from the installation until
# the entire path, each setup source and its build-time hash have been checked.
$ErrorActionPreference='Stop'
$env:PSModulePath=[IO.Path]::Combine($PSHOME,'Modules')
[Environment]::CurrentDirectory=[Environment]::SystemDirectory
Set-Location -LiteralPath ([Environment]::SystemDirectory)

function AssertVibeAcl($descriptor,[bool]$ancestor){
 $trusted=@('S-1-5-18','S-1-5-32-544','S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464')
 if($descriptor.Owner.Value -notin $trusted -or $null -eq $descriptor.DiscretionaryAcl){throw 'Untrusted payload owner or missing ACL'}
 # Ancestors may allow creating siblings, e.g. a directory on the volume root.
 # Changing or deleting an existing path component must require a trusted SID.
 $unsafe=0x500D0150L
 if(!$ancestor){$unsafe=$unsafe -bor 6}
 foreach($ace in $descriptor.DiscretionaryAcl){
  if([int]$ace.AceFlags -band [int][Security.AccessControl.AceFlags]::InheritOnly){continue}
  if($ace -isnot [Security.AccessControl.QualifiedAce]){throw 'Unrecognized payload ACE'}
  if($ace.AceQualifier -eq [Security.AccessControl.AceQualifier]::AccessDenied){continue}
  if($ace.AceQualifier -ne [Security.AccessControl.AceQualifier]::AccessAllowed){throw 'Unrecognized payload access rule'}
  if($ace.SecurityIdentifier.Value -notin $trusted -and ($ace.AccessMask -band $unsafe)){throw 'Untrusted write access on the Vibe Speakers payload path'}
 }
}

function ProtectVibePath([string]$path,[bool]$directory,[bool]$ancestor){
 $handle=[VibeSetupPin]::Open($path,$directory)
 $pins.Add($handle)
 $raw=[Security.AccessControl.RawSecurityDescriptor]::new((Get-Acl -LiteralPath $path).GetSecurityDescriptorBinaryForm(),0)
 AssertVibeAcl $raw $ancestor
}

function AssertVibeExecutable([string]$path,$handle,[string]$raw,[string]$image){
 if((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ieq $raw){return}
 # The release signer modifies the staged PE after CPack. Only a valid
 # embedded signature on the exact same Windows image is an alternative.
 if([VibePeIdentity]::Digest($handle) -ine $image){throw ('Executable differs from the MSI: '+$path)}
 $signature=Get-AuthenticodeSignature -LiteralPath $path
 if($signature.Status -ne 'Valid' -or $signature.SignatureType -ne 'Authenticode'){throw ('Expected a valid embedded signature: '+$path)}
}

function ProtectVibeFolders([string]$root){
 if($root -notmatch '^[A-Za-z]:\\' -or $root.Substring(2).Contains(':') -or [IO.Path]::GetFullPath($root) -ine $root){throw 'Expected a local canonical folder'}
 $volume=[IO.Path]::GetPathRoot($root)
 $drive=[IO.DriveInfo]::new($volume)
 if($drive.DriveFormat -ne 'NTFS' -or $drive.DriveType -notin @('Fixed','Removable')){throw 'Expected a local NTFS folder'}
 $parent=$volume
 ProtectVibePath $parent $true $true
 foreach($part in $root.Substring($volume.Length).Split('\')){
  if(!$part -or $part.EndsWith('.') -or $part.EndsWith(' ')){throw 'Invalid path component'}
  $parent=[IO.Path]::Combine($parent,$part)
  ProtectVibePath $parent $true ($parent -ine $root)
 }
}

function NeedsVibeRemoval([string]$users,[string]$root){
 # A disabled install or an unrelated old journal must not block an ordinary
 # uninstall. Make the no-work decision from protected state, before any code
 # from the target directory runs. The remover rechecks ownership under its lock.
 $pins=[Collections.Generic.List[IDisposable]]::new()
 try{
  ProtectVibeFolders $users
  foreach($dir in [IO.Directory]::EnumerateDirectories($users)){
   ProtectVibePath $dir $true $false
   $file=[IO.Path]::Combine($dir,'setup.json')
   try{$null=[IO.File]::GetAttributes($file)}catch [IO.FileNotFoundException]{continue}
   ProtectVibePath $file $false $false
   $state=Get-Content -LiteralPath $file -Raw|ConvertFrom-Json
   if($state.Schema -cne 'vibe-speakers-setup/1' -or $state.UserSid -cne [IO.Path]::GetFileName($dir)){throw 'Unexpected Vibe Speakers journal identity'}
   if($state.Phase -ne 'Removed' -and $state.InstallRoot -ieq $root){return $true}
  }
  return $false
 }finally{foreach($pin in $pins){$pin.Dispose()}}
}

$pins=[Collections.Generic.List[IDisposable]]::new()
try{
 if($action -eq 'Remove'){
  $users=[IO.Path]::Combine([Environment]::GetFolderPath('CommonApplicationData'),'VibeSpeakers\users')
  try{$null=[IO.File]::GetAttributes($users)}
  catch [IO.DirectoryNotFoundException]{return}
  catch [IO.FileNotFoundException]{return}
 }
 Add-Type @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;
public static class VibeSetupPin {
 [StructLayout(LayoutKind.Sequential)] struct Info {
  public uint Attributes; public System.Runtime.InteropServices.ComTypes.FILETIME Created,Accessed,Written;
  public uint Volume,SizeHigh,SizeLow,Links,IndexHigh,IndexLow;
 }
 [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern SafeFileHandle CreateFileW(string path,uint access,uint share,IntPtr sa,uint mode,uint flags,IntPtr template);
 [DllImport("kernel32.dll",SetLastError=true)] static extern bool GetFileInformationByHandle(SafeFileHandle handle,out Info info);
 [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern uint GetFinalPathNameByHandleW(SafeFileHandle handle,StringBuilder path,uint size,uint flags);
 public static SafeFileHandle Open(string path,bool directory) {
  // Read/list access engages share checking, including existing writers and deleters.
  var h=CreateFileW(path,0x80000000,1,IntPtr.Zero,3,0x02200000,IntPtr.Zero);
  if(h.IsInvalid)throw new Win32Exception(Marshal.GetLastWin32Error());
  try {
   Info i;
   if(!GetFileInformationByHandle(h,out i))throw new Win32Exception(Marshal.GetLastWin32Error());
   if((i.Attributes&0x400)!=0 || directory!=((i.Attributes&0x10)!=0) || (!directory && i.Links!=1))
    throw new InvalidOperationException("Unexpected link or payload type");
   var name=new StringBuilder(32768);
   uint n=GetFinalPathNameByHandleW(h,name,(uint)name.Capacity,0);
   if(n==0 || n>=name.Capacity || !String.Equals(name.ToString().TrimEnd('\\'),(@"\\?\"+path).TrimEnd('\\'),StringComparison.OrdinalIgnoreCase))
    throw new InvalidOperationException("Payload path does not resolve to its canonical name");
   return h;
  } catch {h.Dispose();throw;}
 }
}
'@
 $root=$installRoot.TrimEnd('\')
 if($action -eq 'Remove' -and !(NeedsVibeRemoval $users $root)){return}
 # EMBED_VIBE_PE_IDENTITY
 $hostRaw,$hostImage,$bridgeRaw,$bridgeImage,$markerHash,$lockHash=$payload.Split(' ')
 ProtectVibeFolders $root
 $setup=[IO.Path]::Combine($root,'VibeSpeakers\Setup')
 foreach($relative in @('VibeSpeakers','VibeSpeakers\Setup','tools')){ProtectVibePath ([IO.Path]::Combine($root,$relative)) $true $false}
 foreach($entry in @(@('sunshine.exe',$hostRaw,$hostImage),@('tools\VibeUsbBridge.exe',$bridgeRaw,$bridgeImage))){
  $file=[IO.Path]::Combine($root,$entry[0])
  ProtectVibePath $file $false $false
  AssertVibeExecutable $file $pins[$pins.Count-1] $entry[1] $entry[2]
 }
 $marker=[IO.Path]::Combine($root,'VibeSpeakers\installed-payload.json')
 ProtectVibePath $marker $false $false
 if((Get-FileHash -LiteralPath $marker).Hash -ine $markerHash){throw 'Vibe payload marker differs from the MSI'}
 foreach($name in $expected.Keys){
  $file=[IO.Path]::Combine($setup,$name)
  ProtectVibePath $file $false $false
  if((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ine $expected[$name]){throw ('Setup source differs from the MSI: '+$name)}
 }
 if($action -eq 'Install'){
  foreach($relative in @('drivers','drivers\usbip-win2')){ProtectVibePath ([IO.Path]::Combine($root,$relative)) $true $false}
  $lockFile=[IO.Path]::Combine($root,'drivers\usbip-win2\release-lock.json')
  ProtectVibePath $lockFile $false $false
  if((Get-FileHash -LiteralPath $lockFile).Hash -ine $lockHash){throw 'USB/IP release lock differs from the MSI'}
  $lock=Get-Content -LiteralPath $lockFile -Raw|ConvertFrom-Json
  foreach($name in @('usbip2_ude.inf','usbip2_ude.sys','usbip2_ude.cat','usbip2_filter.inf','usbip2_filter.sys','usbip2_filter.cat')){
   $file=[IO.Path]::Combine($root,'drivers\usbip-win2',$name)
   ProtectVibePath $file $false $false
   if((Get-FileHash -LiteralPath $file).Hash -ine $lock.files.$name){throw ('USB/IP file differs from the package: '+$name)}
  }
 }
 if($action -eq 'Remove'){& ([IO.Path]::Combine($setup,'Remove-Installed.ps1'))}
 else{& ([IO.Path]::Combine($setup,'Invoke-AdminSetup.ps1')) -Action $action -TargetUserSid $account -InstallerTransaction $transaction -BootReceipt $receipt -ConfirmSetup}
 if(!$?){throw 'Vibe Speakers helper returned an error'}
}catch{
 Write-Output ('VIBE_SPEAKERS_WARNING: '+$_.Exception.Message)
 exit 1
}finally{
 foreach($pin in $pins){$pin.Dispose()}
}
