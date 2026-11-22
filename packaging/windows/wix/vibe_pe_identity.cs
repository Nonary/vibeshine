using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

// Use the Windows PE subject provider for the content identity across signing.
public static class VibePeIdentity {
    [DllImport("wintrust.dll", ExactSpelling=true, CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool CryptCATAdminAcquireContext2(out IntPtr context, IntPtr subsystem, string algorithm, IntPtr policy, uint flags);
    [DllImport("wintrust.dll", ExactSpelling=true, SetLastError=true)]
    static extern bool CryptCATAdminCalcHashFromFileHandle2(IntPtr context, SafeFileHandle file, ref uint size, [Out] byte[] hash, uint flags);
    [DllImport("wintrust.dll", ExactSpelling=true)]
    static extern bool CryptCATAdminReleaseContext(IntPtr context, uint flags);

    public static string Digest(SafeFileHandle file) {
        IntPtr context;
        if (!CryptCATAdminAcquireContext2(out context, IntPtr.Zero, "SHA256", IntPtr.Zero, 0))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        try {
            var hash = new byte[32];
            uint size = (uint)hash.Length;
            if (!CryptCATAdminCalcHashFromFileHandle2(context, file, ref size, hash, 0))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            if (size != hash.Length) throw new InvalidOperationException("Expected a Windows SHA-256 image digest");
            return BitConverter.ToString(hash).Replace("-", "");
        } finally { CryptCATAdminReleaseContext(context, 0); }
    }
}
