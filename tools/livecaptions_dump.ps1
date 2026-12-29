# Windows のライブキャプションの字幕を、出ている間ずっと書き出す（docs/measurement.md M4）。
# 字幕の窓の文字を UI Automation で読むだけで、音声は扱わない。読んだまま1行ずつ残し、つなぐのは wer.py。
#
#   powershell -File tools\livecaptions_dump.ps1 -Seconds 180 -Out measurements\raw\lecture01_lc.txt
#
# 先にライブキャプション（Windows キー + Ctrl + L）を開き、言語を英語にしておく。
param([Parameter(Mandatory)][int]$Seconds, [Parameter(Mandatory)][string]$Out)
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$A = [System.Windows.Automation.AutomationElement]
function Find-Element($Root, $Scope, $Property, $Value) {
    $Root.FindFirst($Scope, (New-Object System.Windows.Automation.PropertyCondition($Property, $Value)))
}
$window = Find-Element $A::RootElement 'Children' $A::ClassNameProperty 'LiveCaptionsDesktopWindow'
if (-not $window) { Write-Error 'ライブキャプションの窓が見つかりません'; exit 1 }
$path = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Out)
$file = New-Object System.IO.StreamWriter($path, $false, (New-Object System.Text.UTF8Encoding $false))
$last = ''
$clock = [System.Diagnostics.Stopwatch]::StartNew()
try {
    while ($clock.Elapsed.TotalSeconds -lt $Seconds) {
        $block = Find-Element $window 'Descendants' $A::AutomationIdProperty 'CaptionsTextBlock'
        $text = if ($block) { $block.Current.Name -replace '\s+', ' ' } else { '' }
        if ($text -and $text -ne $last) { $file.WriteLine($text); $file.Flush(); $last = $text }
        Start-Sleep -Milliseconds 500
    }
} finally { $file.Close() }
