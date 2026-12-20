param([Parameter(Mandatory = $true)][string]$Plan)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$speaker = [System.Speech.Synthesis.SpeechSynthesizer]::new()
$windowsSpeaker = $null
$windowsVoicesChecked = $false
try {
    $voices = @($speaker.GetInstalledVoices() | Where-Object Enabled | ForEach-Object VoiceInfo)
    $lines = Get-Content -LiteralPath $Plan -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($line in $lines) {
        $languageVoices = @($voices | Where-Object { $_.Culture.TwoLetterISOLanguageName -eq $line.language })
        $voice = $languageVoices | Where-Object { $_.Gender.ToString() -eq $line.gender } | Select-Object -First 1
        if (-not $voice) {
            if (-not $windowsVoicesChecked) {
                $windowsVoicesChecked = $true
                $windowsVoices = @()
                try {
                    Add-Type -AssemblyName System.Runtime.WindowsRuntime
                    $speechType = [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType=WindowsRuntime]
                    $streamType = [Windows.Media.SpeechSynthesis.SpeechSynthesisStream, Windows.Media.SpeechSynthesis, ContentType=WindowsRuntime]
                    $asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
                        $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and $_.GetParameters().Length -eq 1 -and
                        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
                    } | Select-Object -First 1
                    if ($asTask) { $windowsVoices = @($speechType::AllVoices) }
                } catch {
                    Write-Verbose "Windows Runtime speech unavailable: $_"
                }
            }
            $windowsVoice = $windowsVoices | Where-Object {
                $_.Language.Split('-')[0] -eq $line.language -and $_.Gender.ToString() -eq $line.gender
            } | Select-Object -First 1
            if ($windowsVoice) {
                if (-not $windowsSpeaker) { $windowsSpeaker = $speechType::new() }
                $windowsSpeaker.Voice = $windowsVoice
                $operation = $windowsSpeaker.SynthesizeTextToStreamAsync([string]$line.text)
                $task = $asTask.MakeGenericMethod($streamType).Invoke($null, @($operation))
                $response = $task.GetAwaiter().GetResult()
                $source = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($response)
                try {
                    $destination = [IO.File]::Create($line.path)
                    try { $source.CopyTo($destination) } finally { $destination.Dispose() }
                } finally { $source.Dispose() }
                continue
            }
            $voice = $languageVoices | Select-Object -First 1
        }
        if (-not $voice) { throw "No installed text-to-speech voice for language $($line.language)." }
        $speaker.SelectVoice($voice.Name)
        $speaker.SetOutputToWaveFile($line.path)
        $speaker.Speak([string]$line.text)
        $speaker.SetOutputToNull()
    }
} finally {
    if ($windowsSpeaker) { $windowsSpeaker.Dispose() }
    $speaker.Dispose()
}
