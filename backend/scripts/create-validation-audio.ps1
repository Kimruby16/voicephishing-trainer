$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$validationBackend = Split-Path $PSScriptRoot -Parent
$validationDirectory = Join-Path $validationBackend 'data\validation'
[System.IO.Directory]::CreateDirectory($validationDirectory) | Out-Null
$validationAudio = Join-Path $validationDirectory 'trainee-ko.wav'
$validationPhrase = [System.IO.File]::ReadAllText((Join-Path $PSScriptRoot 'validation-phrase-ko.txt'), [System.Text.Encoding]::UTF8)
$validationSynth = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $validationSynth.SelectVoice('Microsoft Heami Desktop')
    $validationFormat = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
    $validationSynth.SetOutputToWaveFile($validationAudio, $validationFormat)
    $validationSynth.Speak($validationPhrase)
} finally {
    $validationSynth.Dispose()
}
Write-Output 'Created data/validation/trainee-ko.wav (synthetic Korean speech)'
