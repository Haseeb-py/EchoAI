$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$env:DATABASE_URL = 'sqlite:///' + ($env:TEMP -replace '\\', '/') + '/echoai-module6-e2e.db'
$env:PYTHONPATH = Join-Path $repo 'echoai-backend'
$fixture = & (Join-Path $repo 'echoai-backend/.venv/Scripts/python.exe') (Join-Path $PSScriptRoot 'seed_module6_e2e.py')
if ($LASTEXITCODE -ne 0) { throw 'Could not seed the acceptance database.' }
$fixture | Set-Content -Encoding ascii (Join-Path $env:TEMP 'echoai-module6-fixture.json')

Add-Type -AssemblyName System.Speech
$format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(
    48000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$samples = @{
    'risk' = 'I want to speak to a human supervisor right now. This is unacceptable.'
    'customer' = 'I left my blue umbrella by the door.'
}
foreach ($sample in $samples.GetEnumerator()) {
    $voice = [System.Speech.Synthesis.SpeechSynthesizer]::new()
    try {
        $voice.SetOutputToWaveFile((Join-Path $env:TEMP "echoai-module6-$($sample.Key).wav"), $format)
        $voice.SpeakSsml("<speak version='1.0' xml:lang='en-US' xmlns='http://www.w3.org/2001/10/synthesis'><break time='1s'/>$($sample.Value)<break time='5s'/></speak>")
    } finally {
        $voice.Dispose()
    }
}
