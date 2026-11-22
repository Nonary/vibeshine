param([Parameter(Mandatory)][string]$Stage,[Parameter(Mandatory)][string]$Destination)
$ErrorActionPreference='Stop'
Add-Type -Path (Join-Path $PSScriptRoot 'vibe_pe_identity.cs')
# The order is part of the private six-digest MSI resource. The Windows image
# digest permits later Authenticode signing of exactly the staged executable.
$values=@(
 foreach($relative in 'application\sunshine.exe','application\tools\VibeUsbBridge.exe'){
  $path=Join-Path $Stage $relative
  $file=[IO.File]::OpenRead($path)
  try{
   (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
   [VibePeIdentity]::Digest($file.SafeFileHandle)
  }finally{$file.Dispose()}
 }
 foreach($relative in 'application\VibeSpeakers\installed-payload.json','usbip_transport\drivers\usbip-win2\release-lock.json'){
  (Get-FileHash -LiteralPath (Join-Path $Stage $relative) -Algorithm SHA256).Hash
 }
)
[IO.File]::WriteAllText($Destination,($values -join ' '),[Text.Encoding]::ASCII)
