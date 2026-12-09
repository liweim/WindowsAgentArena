# Freeze Store app versions (including Microsoft Photos) in benchmark VMs.
# This disables automatic updates, not an application's own mandatory update UI.
$ErrorActionPreference = 'Stop'
$policy = 'HKLM:\SOFTWARE\Policies\Microsoft\WindowsStore'
New-Item -Path $policy -Force | Out-Null
New-ItemProperty -Path $policy -Name AutoDownload -PropertyType DWord -Value 2 -Force | Out-Null

# Disable only automatic app update scans; keep Store licensing, AppX and
# installation services available so existing packaged applications can launch.
$updateTasks = @(
    @{Path='\Microsoft\Windows\WindowsUpdate\'; Name='Automatic App Update'},
    @{Path='\Microsoft\Windows\InstallService\'; Name='ScanForUpdates'},
    @{Path='\Microsoft\Windows\InstallService\'; Name='ScanForUpdatesAsUser'}
)
foreach ($item in $updateTasks) {
    try {
        $task = Get-ScheduledTask -TaskPath $item.Path -TaskName $item.Name -ErrorAction SilentlyContinue
        if ($task) {
            $task | Disable-ScheduledTask -ErrorAction Stop | Out-Null
        }
    } catch {
        Write-Warning "Unable to disable $($item.Path)$($item.Name): $_"
    }
}
Write-Host 'Microsoft Store automatic app updates disabled (including Photos).'
