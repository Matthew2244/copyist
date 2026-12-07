# CopyistApp.ps1 - Copyist with native Windows dialogs a screen reader
# reads. Double-click Copyist.bat next to this file, or run:
#   powershell -ExecutionPolicy Bypass -File CopyistApp.ps1
#
# Needs Python 3 from python.org (tick "Add python.exe to PATH").
# Everything else is in this repository - no other installs.
#
# HONESTY NOTE: written on a Mac, not yet run on a real Windows
# machine. The controls are plain WinForms - buttons, a list box, the
# standard file dialog - chosen because NVDA and JAWS read them well.
# If something misbehaves, that is a bug worth reporting.
#
# -SelfTest checks an installed copy without opening a window: the
# engine answers and WinSparkle loads. CI runs it on the installed app.

param([switch]$SelfTest)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName Microsoft.VisualBasic

$root = Split-Path -Parent $PSScriptRoot
$chartPy = Join-Path $root 'prototype\chart.py'
$lastFile = Join-Path $env:APPDATA 'copyist-last-chart.txt'
# 'yes' reopens the last chart at launch; anything else (the default)
# opens on Home with no chart, the last one a single press away.
# 2026-12-02, his ask: "I don't want that every time"
$reopenFile = Join-Path $env:APPDATA 'copyist-reopen-last.txt'
# the chart this window is working on; empty until one is chosen
$script:current = ''

function Last-Chart {
    if (Test-Path $lastFile) {
        $l = (Get-Content $lastFile -Raw).Trim()
        if ($l -and (Test-Path $l)) { return $l }
    }
    return $null
}

function Reopen-On {
    (Test-Path $reopenFile) -and ((Get-Content $reopenFile -Raw).Trim() -eq 'yes')
}

function Set-Current([string]$p) {
    $script:current = $p
    Set-Content -Path $lastFile -Value $p
}

function Show-Info([string]$msg) {
    [System.Windows.Forms.MessageBox]::Show($msg, 'Copyist') | Out-Null
}

$py = $null
foreach ($cand in @('py', 'python', 'python3')) {
    if (Get-Command $cand -ErrorAction SilentlyContinue) { $py = $cand; break }
}
if (-not $py) {
    Show-Info ("Copyist needs Python 3. Install it free from " +
        "python.org and tick 'Add python.exe to PATH', then run this again.")
    exit 1
}
if (-not (Test-Path $chartPy)) {
    Show-Info "Cannot find prototype\chart.py next to this app - keep the windows folder inside the copyist folder."
    exit 1
}

# ---- Updates -------------------------------------------------------
# An installed copy (Copyist-Setup.exe, which leaves unins000.exe beside
# it) updates through WinSparkle, Sparkle's Windows twin. WinSparkle
# never looks or opens a window by itself here: a window popping up
# mid-build is one a screen reader lands in with no idea why. Copyist
# reads the update list itself 20 seconds after opening and every four
# hours, and says once per version that a new one is out, only while
# its window is in front. WinSparkle's own window opens when asked:
# Settings tab, Check for updates. A copy run from a folder (Copyist.bat
# in a checkout) has no updater: git pull updates it.

$version = '0.0.0'
$versionFile = Join-Path $root 'VERSION'
if (Test-Path $versionFile) { $version = (Get-Content $versionFile -Raw).Trim() }
$installed = Test-Path (Join-Path $root 'unins000.exe')
$feed = 'https://github.com/Matthew2244/copyist/releases/latest/download/appcast-windows.xml'
$updateKey = 'TJlHNK3idLU77+cj97Pwh4xeuvFhhIVm32CLFwN5Dz0='
$toldFile = Join-Path $env:APPDATA 'copyist-told-update.txt'
$script:sparkle = $false
$script:untold = $null
$script:newer = $null

Add-Type -ReferencedAssemblies System.Windows.Forms -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Windows.Forms;
public static class CopyistSparkle {
    [DllImport("kernel32", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr LoadLibraryW(string path);
    [DllImport("WinSparkle.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern void win_sparkle_set_appcast_url(
        [MarshalAs(UnmanagedType.LPStr)] string url);
    [DllImport("WinSparkle.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern int win_sparkle_set_eddsa_public_key(
        [MarshalAs(UnmanagedType.LPStr)] string key);
    [DllImport("WinSparkle.dll", CallingConvention = CallingConvention.Cdecl,
               CharSet = CharSet.Unicode)]
    static extern void win_sparkle_set_app_details(string company,
        string app, string version);
    [DllImport("WinSparkle.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern void win_sparkle_set_automatic_check_for_updates(int on);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    public delegate int CanShutdown();
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    public delegate void Shutdown();
    [DllImport("WinSparkle.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern void win_sparkle_set_can_shutdown_callback(CanShutdown cb);
    [DllImport("WinSparkle.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern void win_sparkle_set_shutdown_request_callback(Shutdown cb);
    [DllImport("WinSparkle.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern void win_sparkle_init();
    [DllImport("WinSparkle.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern void win_sparkle_cleanup();
    [DllImport("WinSparkle.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern void win_sparkle_check_update_with_ui();

    // kept here for as long as WinSparkle may call them
    static CanShutdown can = () => 1;
    static Shutdown shut = OnShutdown;
    static Form window;
    static bool started;

    // the right WinSparkle.dll for this process, by full path: once it
    // is loaded, the DllImports above find it by name
    public static bool Load(string dll) {
        return System.IO.File.Exists(dll) && LoadLibraryW(dll) != IntPtr.Zero;
    }
    public static bool Start(Form w, string feed, string key, string version) {
        window = w;
        win_sparkle_set_appcast_url(feed);
        if (win_sparkle_set_eddsa_public_key(key) == 0) return false;
        win_sparkle_set_app_details("Matthew Whitaker", "Copyist", version);
        win_sparkle_set_automatic_check_for_updates(0);
        win_sparkle_set_can_shutdown_callback(can);
        win_sparkle_set_shutdown_request_callback(shut);
        win_sparkle_init();
        started = true;
        return true;
    }
    public static void Check() { if (started) win_sparkle_check_update_with_ui(); }
    public static void Stop() { if (started) { started = false; win_sparkle_cleanup(); } }
    // the new installer is downloaded and ready: close, so it can run
    static void OnShutdown() {
        Form w = window;
        if (w != null && w.IsHandleCreated)
            w.BeginInvoke((MethodInvoker)delegate { w.Close(); });
    }
}
'@

function Sparkle-Dll {
    $arch = 'x64'
    try {
        if ([System.Runtime.InteropServices.RuntimeInformation]::ProcessArchitecture -eq 'Arm64') {
            $arch = 'ARM64'
        }
    } catch {
        if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { $arch = 'ARM64' }
    }
    return Join-Path $PSScriptRoot "$arch\WinSparkle.dll"
}

function Newer-Than([string]$a, [string]$b) {
    try { return ([version]$a) -gt ([version]$b) } catch { return $false }
}

function Run-Chart([string]$argline) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $py
    $psi.Arguments = '"' + $chartPy + '" ' + $argline
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    $p = [System.Diagnostics.Process]::Start($psi)
    # drain stderr in the background while stdout reads: two full
    # pipes read one after the other is the classic deadlock
    $errTask = $p.StandardError.ReadToEndAsync()
    $out = $p.StandardOutput.ReadToEnd()
    $err = $errTask.Result
    $p.WaitForExit()
    return ($out + $err).Trim()
}

if ($SelfTest) {
    $problems = @()
    $desk = Run-Chart 'settings'
    if (-not $desk -or $desk -match 'Traceback') {
        $problems += "the engine didn't answer: $desk"
    }
    $dll = Sparkle-Dll
    if (-not [CopyistSparkle]::Load($dll)) {
        $problems += "WinSparkle didn't load from $dll"
    }
    if ($problems.Count) { $problems | ForEach-Object { "FAIL: $_" }; exit 1 }
    "OK: Copyist $version, engine answers, WinSparkle loads ($dll)"
    exit 0
}

function Tail([string]$text, [int]$n) {
    $lines = $text -split "`n"
    if ($lines.Count -le $n) { return $text }
    return ($lines[-$n..-1] -join "`n")
}

function Choose-FromList([string]$prompt, [string[]]$items) {
    $f = New-Object System.Windows.Forms.Form
    $f.Text = 'Copyist'
    $f.Width = 640; $f.Height = 460
    $f.StartPosition = 'CenterScreen'
    $lbl = New-Object System.Windows.Forms.Label
    $lbl.Text = $prompt; $lbl.Dock = 'Top'; $lbl.Height = 60
    $lb = New-Object System.Windows.Forms.ListBox
    $lb.Dock = 'Fill'
    foreach ($i in $items) { [void]$lb.Items.Add($i) }
    if ($lb.Items.Count -gt 0) { $lb.SelectedIndex = 0 }
    $panel = New-Object System.Windows.Forms.FlowLayoutPanel
    $panel.Dock = 'Bottom'; $panel.Height = 44
    $panel.FlowDirection = 'RightToLeft'
    $ok = New-Object System.Windows.Forms.Button
    $ok.Text = 'OK'; $ok.DialogResult = 'OK'
    $cancel = New-Object System.Windows.Forms.Button
    $cancel.Text = 'Cancel'; $cancel.DialogResult = 'Cancel'
    $panel.Controls.Add($ok); $panel.Controls.Add($cancel)
    $f.Controls.Add($lb); $f.Controls.Add($lbl); $f.Controls.Add($panel)
    $f.AcceptButton = $ok      # Enter chooses
    $f.CancelButton = $cancel  # Escape backs out
    $lb.Add_DoubleClick({ $f.DialogResult = 'OK'; $f.Close() })
    if ($f.ShowDialog() -eq 'OK' -and $lb.SelectedItem) {
        return [string]$lb.SelectedItem
    }
    return $null
}

function Pick-Chart {
    # the chart the window says it is working on. With none open, the
    # last one is offered first, then the file dialog; nothing is
    # opened behind the writer's back. "Open a chart" (Ctrl+O) changes it.
    if ($script:current -and (Test-Path $script:current)) {
        return $script:current
    }
    $last = Last-Chart
    if ($last) {
        $n = [System.IO.Path]::GetFileNameWithoutExtension($last)
        $c = Choose-FromList 'No chart is open. Which one?' @(
            "$n - the last one you worked on", 'Another chart...', 'Back')
        if (-not $c -or $c -eq 'Back') { return $null }
        if ($c -like "$n - *") { Set-Current $last; Update-Working; return $last }
    }
    $p = Open-Chart
    if ($p) { Update-Working }
    return $p
}

function Open-Chart {
    $dlg = New-Object System.Windows.Forms.OpenFileDialog
    $dlg.Title = 'Pick a .chart file'
    $dlg.Filter = 'Chart files (*.chart)|*.chart|All files (*.*)|*.*'
    if ($dlg.ShowDialog() -ne 'OK') { return $null }
    Set-Current $dlg.FileName
    return $dlg.FileName
}

function Open-Talk([string]$p, [string]$cmd) {
    # a conversation runs in a real console window, which NVDA and JAWS
    # read natively. It waits for a key at the end, so the last thing
    # said ("Saved 4 notes...") is still there to be read - a window
    # that closes on its own takes the answer with it.
    Set-Current $p
    $line = '/c "' + $py + ' "' + $chartPy + '" "' + $p + '" ' + $cmd +
        ' & echo. & echo Done. Press any key to close this window. & pause >nul"'
    Start-Process -FilePath 'cmd.exe' -ArgumentList $line
}

function Do-Sounds {
    # the sound shelf: what is installed, what could be, and an install
    # that runs in a real console so the screen reader hears progress
    $desk = Run-Chart 'sounds list'
    $keys = @(($desk -split "`n") | ForEach-Object { $_.Trim() } |
        Where-Object { $_ -like '*not installed' } |
        ForEach-Object { ($_ -split ':')[0] })
    if ($keys.Count -eq 0) {
        Show-Info ($desk + "`nEverything is already on the shelf.")
        return
    }
    $c = Choose-FromList ($desk + "`nInstall which?") (
        @('Everything the band plays') + $keys + @('Back'))
    if (-not $c -or $c -eq 'Back') { return }
    $what = if ($c -eq 'Everything the band plays') { 'band' } else { $c }
    $line = '/c "' + $py + ' "' + $chartPy + '" sounds install ' + $what +
        ' & echo. & echo Done. Press any key to close this window. & pause >nul"'
    Start-Process -FilePath 'cmd.exe' -ArgumentList $line
}

function Offer-Teach([string]$p, [string]$log) {
    # after a build: if the take played notes Copyist could not name,
    # offer the conversation that names them - once, then every chart
    # from that library or kit reads right
    $opts = @()
    if ($log -like "*aren't General MIDI drums*") {
        $opts += 'Name the drum notes - what each note is on your kit' }
    if ($log -like '*has no name yet*') {
        $opts += 'Name the keyswitches - what each unnamed key does' }
    if ($log -like '*print twice that a repeat*') {
        $f = Choose-FromList ('Some bars print twice that a repeat or a ' +
            'D.S. would print once. Fold them into the chart? The old ' +
            'chart is kept beside it.') @('Fold the repeats', 'Not now')
        if ($f -eq 'Fold the repeats') {
            Show-Info (Run-Chart ('"' + $p + '" fold --write'))
        }
    }
    if (-not $opts) { return }
    $c = Choose-FromList ('Your demo played notes Copyist could not name ' +
        'yet. Teach it now? It asks one at a time and remembers.') (
        $opts + @('Not now'))
    if ($c -like 'Name the drum*') { Open-Talk $p 'drums' }
    elseif ($c -like 'Name the key*') { Open-Talk $p 'keys' }
}

$buildLog = Join-Path $env:APPDATA 'copyist-build.log'
$buildState = Join-Path $env:APPDATA 'copyist-build.json'

function Do-Build([string]$mode, [string]$doing) {
    # the build runs in the background - the menu comes straight back,
    # and 'How is the build going' answers whenever you ask. Never a
    # timer: a dialog that talks over a screen reader is noise.
    $p = Pick-Chart
    if (-not $p) { return }
    Do-BuildKnown $p $mode $doing
}

function Do-HowGoes {
    if (-not (Test-Path $buildState)) {
        Show-Info 'No build has been started from here yet.'
        return
    }
    $st = Get-Content $buildState -Raw | ConvertFrom-Json
    $log = if (Test-Path $buildLog) {
        Get-Content $buildLog -Raw -ErrorAction SilentlyContinue } else { '' }
    if (-not $log) { $log = '' }
    $lines = ($log -split "`n") | Where-Object { $_.Trim() }
    $prog = $lines | Where-Object { $_ -like 'progress:*' } |
        Select-Object -Last 1
    $plain = $lines | Where-Object { $_ -notlike 'progress:*' }
    $running = Get-Process -Id $st.pid -ErrorAction SilentlyContinue
    if ($running) {
        $word = if ($prog) { ($prog -replace '^progress:\s*', '') }
                else { 'warming up' }
        Show-Info ("Still going: " + $st.name + " - " + $word)
    } else {
        $tail = if ($plain) {
            ($plain | Select-Object -Last 8) -join "`n" } else { 'Done.' }
        Show-Info ("Finished: " + $st.name + "`n`n" + $tail)
        if ($st.path) { Offer-Teach $st.path $log }
    }
}

function Do-Listen {
    $p = Pick-Chart
    if (-not $p) { return }
    $bar = [Microsoft.VisualBasic.Interaction]::InputBox(
        'Start at which bar? Your DAW number is fine. Empty means the top.',
        'Copyist', '')
    $solo = [Microsoft.VisualBasic.Interaction]::InputBox(
        'Solo who? Name parts like: bari, bone. Empty means the whole band.',
        'Copyist', '')
    $mode = 'l'
    if ($bar -match '^\d+$') { $mode += ' --from-bar ' + $bar }
    if ($solo.Trim()) { $mode += ' --solo "' + $solo.Trim() + '"' }
    Set-Current $p
    Do-BuildKnown $p $mode ('Bouncing the listen. The band warms up.')
}

function Do-BuildKnown([string]$p, [string]$mode, [string]$doing) {
    # Do-Build without the chart question - the caller already asked
    if (Test-Path $buildState) {
        $st = Get-Content $buildState -Raw | ConvertFrom-Json
        if (Get-Process -Id $st.pid -ErrorAction SilentlyContinue) {
            Show-Info ("A build of '" + $st.name + "' is still going - " +
                "check on it first.")
            return
        }
    }
    Set-Content -Path $buildLog -Value ''
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'cmd.exe'
    $psi.Arguments = ('/c ' + $py + ' "' + $chartPy + '" "' + $p +
        '" ' + $mode + ' > "' + $buildLog + '" 2>&1')
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    $psi.EnvironmentVariables['COPYIST_PROGRESS'] = '1'
    $proc = [System.Diagnostics.Process]::Start($psi)
    @{ pid = $proc.Id; name = (Split-Path -Leaf $p); path = $p } |
        ConvertTo-Json | Set-Content $buildState
    Show-Info ("$doing It runs in the background - keep working, " +
        "and pick 'How is the build going' whenever you want the news.")
}

function Do-ShowFiles {
    # where a build put everything, selected in Explorer: the score's
    # MusicXML when there is one, else the folder itself
    $p = Pick-Chart
    if (-not $p) { return }
    $dir = Join-Path (Split-Path -Parent $p) 'build'
    if (-not (Test-Path $dir)) {
        Show-Info 'Nothing built yet for this chart. Build it first, Ctrl+B.'
        return
    }
    $score = Get-ChildItem -Path $dir -Filter '*score.musicxml' -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($score) {
        Start-Process explorer.exe -ArgumentList ('/select,"' + $score.FullName + '"')
    } else {
        Start-Process explorer.exe -ArgumentList ('"' + $dir + '"')
    }
}

function Do-Export {
    # the export picker, one plain question at a time: bars, parts,
    # what to make, the look. Empty keeps the whole song, every part,
    # the settings' exports and the chart's own look.
    $p = Pick-Chart
    if (-not $p) { return }
    $bars = [Microsoft.VisualBasic.Interaction]::InputBox(
        'Which bars? As printed on the pages, like 9-24. Empty for the whole song.',
        'Copyist - Export', '')
    $parts = [Microsoft.VisualBasic.Interaction]::InputBox(
        ('Which parts? Names separated by commas, or score, or parts for every part without the score. Empty for the score and every part. The band: ' +
         ((Run-Chart ('"' + $p + '" parts --labels')) -split "`n" -join ', ')),
        'Copyist - Export', '')
    $makes = [Microsoft.VisualBasic.Interaction]::InputBox(
        'What to make? Any of pages, listen, braille, braille pages, read-alouds, ireal (an iReal Pro link), midi (the band for your DAW), chords (a chord sheet), separated by commas, or all. Empty uses your settings.',
        'Copyist - Export', '')
    $look = Choose-FromList 'How should the pages look?' @(
        "The chart's own", 'jazz', 'handwritten', 'engraved', 'plain', 'Back')
    if (-not $look -or $look -eq 'Back') { return }
    $mode = 'build'
    if ($bars.Trim()) { $mode += ' --bars "' + $bars.Trim() + '"' }
    if ($parts.Trim()) { $mode += ' --parts "' + $parts.Trim() + '"' }
    if ($makes.Trim()) { $mode += ' --exports "' + $makes.Trim() + '"' }
    if ($look -ne "The chart's own") { $mode += ' --look ' + $look }
    Do-BuildKnown $p $mode 'Exporting what you picked.'
}

function Do-ReadPart {
    $p = Pick-Chart
    if (-not $p) { return }
    $dir = Split-Path -Parent $p
    # read-alouds live next to the chart, unless settings sent them
    # somewhere else (spoken_to)
    $cfgPath = Join-Path $env:USERPROFILE '.config\copyist\config.json'
    if (Test-Path $cfgPath) {
        $cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json
        if ($cfg.spoken_to) { $dir = $cfg.spoken_to }
    }
    $files = Get-ChildItem -Path $dir -Filter '* read aloud.txt' -ErrorAction SilentlyContinue
    if (-not $files) {
        Show-Info 'No read-alouds here yet - build or check the chart first. They land next to the chart, or wherever your settings send them.'
        return
    }
    $c = Choose-FromList 'Which part should Notepad open? A screen reader reads it like a letter.' (
        @($files | ForEach-Object { $_.Name }) + @('Back'))
    if (-not $c -or $c -eq 'Back') { return }
    Start-Process notepad.exe -ArgumentList ('"' + (Join-Path $dir $c) + '"')
}

$settingGroups = [ordered]@{
    'Your charts - name and look'        = @('composer', 'look')
    'When a build lands - ping and open' = @('notify', 'open')
    'What a build makes'                 = @('exports', 'braille_page')
    'Where finished files go'            = @('pages_to', 'listens_to',
                                             'spoken_to', 'braille_to')
    'MIDI and demos'                     = @('midi', 'quant', 'countin',
                                             'read_bars')
    'Sounds - the sample shelf'          = @('use_samples', 'sounds',
                                             'sounds_dir')
    'What the listen makes up'           = @('listen_grooves',
                                             'listen_solos',
                                             'listen_backgrounds',
                                             'listen_endings',
                                             'listen_mutes',
                                             'listen_brushes',
                                             'listen_builds',
                                             'listen_feather',
                                             'listen_take')
}

function Do-Settings {
    while ($true) {
        $g = Choose-FromList ('The defaults desk. Which corner?') (
            @($settingGroups.Keys) + @('Back'))
        if (-not $g -or $g -eq 'Back') { return }
        $desk = Run-Chart 'settings'
        $keys = $settingGroups[$g]
        # the engine indents each setting; match the name exactly, so
        # 'sounds' never claims 'sounds_dir'
        $shown = ($desk -split "`n") | ForEach-Object { $_.Trim() } |
            Where-Object {
                $line = $_; ($keys | Where-Object { $line -like "$_ (*" }) }
        $c = Choose-FromList (($shown -join "`n") +
            "`nChange which one?") ($keys + @('Back'))
        if (-not $c -or $c -eq 'Back') { continue }
        if ($c -eq 'read_bars') {
            # the DAW's numbers, or the printed page's from one
            $v = Choose-FromList "Set $c to:" @('daw', 'page', 'Back')
            if (-not $v -or $v -eq 'Back') { continue }
        } elseif ($c -eq 'listen_take') {
            # a fresh take every build, or one take kept
            $v = Choose-FromList "Set $c to:" @('new', 'same', 'Back')
            if (-not $v -or $v -eq 'Back') { continue }
        } elseif ($c -in @('notify', 'open', 'use_samples') -or $c -like 'listen_*') {
            $v = Choose-FromList "Set $c to:" @('yes', 'no', 'Back')
            if (-not $v -or $v -eq 'Back') { continue }
        } else {
            $hint = ''
            if ($c -eq 'look') {
                $hint = ' The looks are jazz, handwritten, engraved and plain; empty lets each chart decide.'
            }
            if ($c -eq 'sounds') {
                $hint = ' A sample library name or an .sf2 file path; empty plays the plain built-in synth.'
            }
            if ($c -eq 'sounds_dir') {
                $hint = ' Where sample libraries live and download; empty uses the standard spot.'
            }
            if ($c -eq 'midi') {
                $hint = ' The folder your DAW exports land in; play and the pickers start there.'
            }
            if ($c -eq 'quant') {
                $hint = ' How Copyist reads the rhythms you played: eighths, straight, sixteenths or triplets; empty lets each chart decide.'
            }
            if ($c -eq 'countin') {
                $hint = ' Count-in bars offered when a demo says nothing itself; any number, empty reads the demo.'
            }
            if ($c -eq 'braille_page') {
                $hint = ' Standard (40 cells by 25 lines, 11 by 11.5 inch paper), letter (34 by 25), a4 (35 by 28), or cells x lines like 32x25.'
            }
            if ($c -eq 'exports') {
                $hint = ' Any mix of pages, listen, braille, braille pages, read-alouds, ireal, midi and chords, separated by commas - or all.'
            }
            if ($c -like '*_to') {
                $hint = ' A folder path; empty keeps these files with the build.'
            }
            $v = [Microsoft.VisualBasic.Interaction]::InputBox(
                "New value for $c.$hint", 'Copyist', '')
        }
        Show-Info (Run-Chart ('set "' + $c + '=' + $v + '"'))
    }
}

function Do-BringIn {
    # a score, a MIDI demo, or words and chords in any format - the
    # same door as the Mac app's Bring in a file
    $dlg = New-Object System.Windows.Forms.OpenFileDialog
    $dlg.Title = 'Bring in a file - a score, a MIDI demo (several at once make one chart), or words and chords'
    $dlg.Filter = ('Everything Copyist reads|*.musicxml;*.xml;*.mxl;' +
        '*.mscz;*.mid;*.midi;*.txt;*.md;*.rtf;*.doc;*.docx;*.odt;' +
        '*.html;*.htm;*.pdf;*.cho;*.chordpro;*.chopro;*.crd;*.pro;*.abc|' +
        'All files (*.*)|*.*')
    # a DAW's one-file-per-instrument export: pick them all, one chart
    $dlg.Multiselect = $true
    if ($dlg.ShowDialog() -ne 'OK') { return }
    $f = $dlg.FileName
    $ext = [System.IO.Path]::GetExtension($f).ToLower()
    $midis = @($dlg.FileNames | Where-Object {
        @('.mid', '.midi', '.kar', '.smf') -contains
            [System.IO.Path]::GetExtension($_).ToLower() })
    if ($midis.Count -gt 0) {
        # the demo interview is a conversation: a real console window,
        # which NVDA reads natively. Several demos make one chart, and
        # it builds as soon as the interview has written it
        $files = ($midis | ForEach-Object { '"' + $_ + '"' }) -join ' '
        $line = '/c "' + $py + ' "' + $chartPy + '" import ' + $files +
            ' & echo. & echo Done. Press any key to close this window. & pause >nul"'
        Start-Process -FilePath 'cmd.exe' -ArgumentList $line
        return
    }
    $into = ''
    $words = @('.txt', '.md', '.rtf', '.doc', '.docx', '.odt', '.html',
        '.htm', '.pdf')
    if (($words -contains $ext) -and $script:current) {
        $last = $script:current
        if (Test-Path $last) {
            $name = Split-Path -Leaf $last
            $c = Choose-FromList 'Where do these words go?' @(
                "Add them to $name", 'Start a new tune from this file',
                'Back')
            if (-not $c -or $c -eq 'Back') { return }
            if ($c -like 'Add them*') { $into = ' --into "' + $last + '"' }
        }
    }
    $song = ''
    if (-not $into -and ($words -contains $ext -or $ext -in @('.abc', '.cho',
            '.chordpro', '.chopro', '.crd', '.pro'))) {
        # a playlist (an iReal Pro link can be the whole Jazz 1460):
        # ask which song, by name or number
        $listed = Run-Chart ('import "' + $f + '" --list')
        $n = 0
        [void][int]::TryParse(($listed -split ' ')[0], [ref]$n)
        if ($n -gt 1) {
            $pick = [Microsoft.VisualBasic.Interaction]::InputBox(
                ("This file holds $n songs. Type a song's name, or its " +
                 "number from 1 to $n. Leave it empty for the first song."),
                'Which song?', '')
            if ($pick.Trim()) { $song = ' --song "' + $pick.Trim() + '"' }
        }
    }
    $out = Run-Chart ('import "' + $f + '"' + $into + $song)
    # only a real .chart file is the chart made: an error line starts
    # "chart: " too
    $made = ($out -split "`n" | Where-Object {
        $_ -like 'chart: *.chart' -and (Test-Path ($_.Substring(7).Trim())) } |
        Select-Object -Last 1)
    $shown = ($out -split "`n" | Where-Object { $_ -ne $made }) -join "`n"
    if ($made) {
        $path = $made.Substring(7).Trim()
        Set-Current $path
        $shown += "`n`nThis is now the chart you are working on: " +
            (Split-Path -Leaf $path) + '.'
    }
    Show-Info $shown
    if ($made) {
        $path = $made.Substring(7).Trim()
        if ($out -like '*tell me the tune.*') {
            $n = Choose-FromList 'Next: the words have no form yet.' @(
                'Tell me the tune - the roadmap conversation', 'Not now')
            if ($n -like 'Tell me*') { Open-Talk $path 'edit' }
        } else {
            $n = Choose-FromList 'Next?' @('Build it now', 'Not now')
            if ($n -eq 'Build it now') {
                Do-BuildKnown $path '' 'Building the whole desk: pages, the listen MP3, read-alouds and findings.'
            }
        }
    }
}

# ---------------------------------------------------------------- the window
# Five tabs, the Mac app's five. Ctrl+1 to Ctrl+5 jump straight to one
# and put focus on the tab control, so NVDA and JAWS say "Build tab, 2
# of 5" themselves; Ctrl+Tab steps through them, as in any Windows tab
# control. The work has keys too: Ctrl+B builds, Ctrl+Shift+B makes just the braille, Ctrl+E exports a choice of bars and parts, Ctrl+K checks, Ctrl+L
# listens, Ctrl+O opens a chart. Each button names its key in its
# accessible description, so the screen reader says it after the name.

$font = New-Object System.Drawing.Font('Segoe UI', 11)
$headFont = New-Object System.Drawing.Font('Segoe UI Semibold', 15)

$form = New-Object System.Windows.Forms.Form
$form.Text = 'Copyist'
$form.Width = 820; $form.Height = 620
$form.StartPosition = 'CenterScreen'
$form.Font = $font
$form.KeyPreview = $true
$form.AutoScaleMode = 'Dpi'

$working = New-Object System.Windows.Forms.Label
$working.Dock = 'Top'; $working.Height = 40
$working.Padding = New-Object System.Windows.Forms.Padding(12, 10, 12, 0)
$working.AccessibleName = 'Working on'

function Update-Working {
    if ($script:current -and (Test-Path $script:current)) {
        $n = [System.IO.Path]::GetFileNameWithoutExtension($script:current)
        $t = "Working on: $n"
        $form.Text = "Copyist - $n"
    } else {
        $t = 'No chart open'
        $form.Text = 'Copyist'
    }
    # Home's own buttons follow: pick up the last chart, or close this one
    if ($script:pickUp) {
        $last = Last-Chart
        $show = $last -and ($last -ne $script:current) -and -not $script:current
        $script:pickUp.Visible = [bool]$show
        if ($show) {
            $ln = [System.IO.Path]::GetFileNameWithoutExtension($last)
            $script:pickUp.Text = "Open $ln`nThe last chart you worked on."
            $script:pickUp.AccessibleName = "Open $ln"
        }
        $script:closeBtn.Visible = [bool]$script:current
    }
    if ($script:newer) { $t += "   (Copyist $($script:newer) is out: Settings, Check for updates)" }
    $working.Text = $t
    $working.AccessibleName = $t
}

$tabs = New-Object System.Windows.Forms.TabControl
$tabs.Dock = 'Fill'
$tabs.Padding = New-Object System.Drawing.Point(14, 6)
$tabs.AccessibleName = 'Copyist tabs'

$tabNames = @('Home', 'Build', 'Listen and read', 'Conversation',
    'Settings')
$tabBlurbs = @(
    'Pick up a chart, start one, or bring one in.',
    'Build, check, and what changed. Builds run in the background.',
    'Hear the band from any bar, or open a part read aloud.',
    'Tell Copyist the tune, or teach it your keyswitches and drums.',
    'Every setting says what it is set to.')

function New-Page([int]$i) {
    $page = New-Object System.Windows.Forms.TabPage
    $page.Text = $tabNames[$i] + '  (Ctrl+' + ($i + 1) + ')'
    $page.AccessibleName = $tabNames[$i]
    $page.AccessibleDescription = $tabBlurbs[$i]
    $flow = New-Object System.Windows.Forms.FlowLayoutPanel
    $flow.Dock = 'Fill'; $flow.FlowDirection = 'TopDown'
    $flow.WrapContents = $false; $flow.AutoScroll = $true
    $flow.Padding = New-Object System.Windows.Forms.Padding(14)
    $head = New-Object System.Windows.Forms.Label
    $head.Text = $tabNames[$i]; $head.Font = $headFont
    $head.AutoSize = $true
    $head.AccessibleRole = 'StaticText'
    $sub = New-Object System.Windows.Forms.Label
    $sub.Text = $tabBlurbs[$i]; $sub.AutoSize = $true
    $sub.Margin = New-Object System.Windows.Forms.Padding(3, 0, 3, 14)
    $flow.Controls.Add($head); $flow.Controls.Add($sub)
    $page.Controls.Add($flow)
    [void]$tabs.TabPages.Add($page)
    return $flow
}

function Add-Action($flow, [string]$title, [string]$line, [string]$key,
                    [scriptblock]$act) {
    $b = New-Object System.Windows.Forms.Button
    $b.Text = $title + $(if ($key) { "   ($key)" } else { '' }) +
        "`n" + $line
    $b.TextAlign = 'MiddleLeft'
    $b.Width = 700; $b.Height = 64
    $b.Margin = New-Object System.Windows.Forms.Padding(3, 3, 3, 8)
    $b.AccessibleName = $title
    $b.AccessibleDescription = $line + $(if ($key) { " $key." } else { '' })
    $b.Add_Click($act)
    $flow.Controls.Add($b)
}

$chartFlow = New-Page 0
Add-Action $chartFlow 'Open the last chart' 'The last chart you worked on.' '' {
    $l = Last-Chart; if ($l) { Set-Current $l; Update-Working
        Say ('Now working on ' + [System.IO.Path]::GetFileNameWithoutExtension($l) + '.') } }
$script:pickUp = $chartFlow.Controls[$chartFlow.Controls.Count - 1]
Add-Action $chartFlow 'Close this chart' 'Back to Home with no chart open. The file stays where it is.' '' {
    $script:current = ''; Update-Working; Say 'No chart open.' }
$script:closeBtn = $chartFlow.Controls[$chartFlow.Controls.Count - 1]
Add-Action $chartFlow 'Open a chart' 'From your charts folder, or anywhere.' 'Ctrl+O' {
    if (Open-Chart) { Update-Working } }
Add-Action $chartFlow 'Bring in a file' 'A score, a MIDI demo, or words and chords in almost any format.' 'Ctrl+Shift+I' {
    Do-BringIn; Update-Working }
Add-Action $chartFlow 'Tell me the tune' 'The roadmap conversation, in a console your screen reader reads.' 'Ctrl+Shift+T' {
    $p = Pick-Chart; if ($p) { Open-Talk $p 'edit'; Update-Working } }

$buildFlow = New-Page 1
Add-Action $buildFlow 'Build it' 'Everything your settings ask for: pages, the listen MP3, braille, read-alouds and findings.' 'Ctrl+B' {
    Do-Build '' 'Building everything your settings ask for.' }
Add-Action $buildFlow 'Check it' 'Compile only - every measure gets counted, nothing rendered.' 'Ctrl+K' {
    Do-Build 'c' 'Checking the chart - every measure gets counted.' }
Add-Action $buildFlow 'What changed' 'Since the last build, by part and by bar.' 'Ctrl+D' {
    Do-Build 'd' 'Reading what changed since your last build, part by part.' }
Add-Action $buildFlow 'Export' 'Choose the bars, the parts, what to make and the look.' 'Ctrl+E' {
    Do-Export }
Add-Action $buildFlow 'Braille' 'Just the braille: a file for each part, read back against the score.' 'Ctrl+Shift+B' {
    Do-Build 'braille' 'Making the braille, each part read back against the score.' }
Add-Action $buildFlow 'Show the files' 'The build folder in Explorer: the MusicXML for MuseScore, Sibelius, Dorico or Finale, the PDFs, the listen.' 'Ctrl+Shift+X' {
    Do-ShowFiles }
Add-Action $buildFlow 'How is the build going' 'The news on a background build, on a button press, never a timer.' 'F5' {
    Do-HowGoes }

$listenFlow = New-Page 2
Add-Action $listenFlow 'Listen' 'The whole band, or just your chair, from any bar.' 'Ctrl+L' {
    Do-Listen }
Add-Action $listenFlow 'Read a part aloud' 'Opens a part''s read-aloud in Notepad; a screen reader reads it like a letter.' 'Ctrl+R' {
    Do-ReadPart }
Add-Action $listenFlow 'The sound shelf' 'What the band plays on.' '' {
    Show-Info (Run-Chart 'sounds') }

$talkFlow = New-Page 3
Add-Action $talkFlow 'Tell me the tune' 'Describe it in one breath; Copyist writes the sections.' 'Ctrl+Shift+T' {
    $p = Pick-Chart; if ($p) { Open-Talk $p 'edit' } }
Add-Action $talkFlow 'Name the keyswitches' 'Say once what each unnamed key in your demo does.' '' {
    $p = Pick-Chart; if ($p) { Open-Talk $p 'keys' } }
Add-Action $talkFlow 'Name the drum notes' 'Your drum library''s note map, said once and kept.' '' {
    $p = Pick-Chart; if ($p) { Open-Talk $p 'drums' } }

$setFlow = New-Page 4
Add-Action $setFlow 'The settings desk' 'Your name, the look, where files go, how your playing is read.' 'Ctrl+Comma' {
    Do-Settings }
Add-Action $setFlow 'The sound shelf' 'Install the band''s recorded instruments; where they go is in the settings desk.' '' {
    Do-Sounds }
Add-Action $setFlow 'Reopen my last chart when Copyist opens' 'Says whether it is on, and turns it the other way. Off, Copyist opens on Home.' '' {
    if (Reopen-On) { Set-Content $reopenFile 'no'
        Show-Info 'Off. Copyist opens on Home, and your last chart is one press away.' }
    else { Set-Content $reopenFile 'yes'
        Show-Info 'On. Copyist opens straight into the last chart you worked on.' } }
Add-Action $setFlow 'Check for updates' "This is Copyist $version. Shows what's new and installs it." '' {
    Check-Updates }
Add-Action $setFlow 'Help - what this is' 'Copyist in a paragraph.' 'F1' {
    Show-Info ('Copyist turns a chart file - plain words and a ' +
        'played demo - into engraved parts, a conductor score, ' +
        'spoken read-alouds and a listening MP3, all its own ink. ' +
        'Write charts with any text editor; the guide is ' +
        'CHART-WRITING.md. Ctrl+1 to Ctrl+5 move between the tabs.') }

function Go-Tab([int]$i) {
    $tabs.SelectedIndex = $i
    # focus on the tab strip: the screen reader names the tab and its
    # place, "Build tab, 2 of 5", with no speech of our own on top
    [void]$tabs.Focus()
}

$form.Add_KeyDown({
    param($s, $e)
    $k = $e.KeyCode
    if ($e.Control -and -not $e.Alt) {
        $n = [int]$k - [int][System.Windows.Forms.Keys]::D1
        if ($n -ge 0 -and $n -lt 5 -and -not $e.Shift) {
            Go-Tab $n; $e.Handled = $true; $e.SuppressKeyPress = $true
            return
        }
        $e.SuppressKeyPress = $true
        switch ($k) {
            'O' { if (Open-Chart) { Update-Working } }
            'B' {
                if ($e.Shift) { Do-Build 'braille' 'Making the braille, each part read back against the score.' }
                else { Do-Build '' 'Building everything your settings ask for.' }
            }
            'K' { Do-Build 'c' 'Checking the chart - every measure gets counted.' }
            'E' { Do-Export }
            'D' { Do-Build 'd' 'Reading what changed since your last build, part by part.' }
            'L' { Do-Listen }
            'R' { Do-ReadPart }
            'I' { if ($e.Shift) { Do-BringIn; Update-Working } }
            'X' { if ($e.Shift) { Do-ShowFiles } }
            'T' { if ($e.Shift) { $p = Pick-Chart; if ($p) { Open-Talk $p 'edit' } } }
            'Oemcomma' { Go-Tab 4; Do-Settings }
            default { $e.SuppressKeyPress = $false; return }
        }
        $e.Handled = $true
        return
    }
    if ($k -eq 'F5') { Do-HowGoes; $e.Handled = $true }
    if ($k -eq 'F1') {
        Go-Tab 4
        Show-Info 'Ctrl+1 to Ctrl+5 move between the tabs: Home, Build, Listen and read, Conversation, Settings. Ctrl+B builds, Ctrl+Shift+B makes just the braille, Ctrl+E exports a choice of bars and parts, Ctrl+K checks, Ctrl+L listens, Ctrl+O opens a chart, F5 asks how a build is going.'
        $e.Handled = $true
    }
})

function Say([string]$text) {
    # a screen reader speaks this without moving focus (UI Automation
    # notification; .NET Framework 4.8 and later). Older: the label
    # still shows it.
    try {
        [void]$working.AccessibilityObject.RaiseAutomationNotification(
            [System.Windows.Forms.Automation.AutomationNotificationKind]::Other,
            [System.Windows.Forms.Automation.AutomationNotificationProcessing]::ImportantAll,
            $text)
    } catch { }
}

function Check-Updates {
    if (-not $installed) {
        Show-Info ("This is Copyist $version, run from a folder rather " +
            "than installed. A git pull updates it; the installer " +
            "(Copyist-Setup.exe on the releases page) updates itself.")
        return
    }
    if (-not $script:sparkle) {
        Show-Info "Copyist's updater didn't start. Download the newest Copyist-Setup.exe from github.com/Matthew2244/copyist/releases."
        return
    }
    [CopyistSparkle]::Check()
}

function Tell-Update {
    $v = $script:untold
    if (-not $v -or [System.Windows.Forms.Form]::ActiveForm -ne $form) { return }
    $script:untold = $null
    try { Set-Content $toldFile $v } catch { }
    Update-Working
    Say "Copyist $v is out. Settings tab, Check for updates, gets it."
}

function Look-ForUpdate {
    # reads WinSparkle's own list: the version is all this needs
    $wc = New-Object System.Net.WebClient
    $wc.Headers['User-Agent'] = "Copyist/$version"
    $wc.Add_DownloadStringCompleted({
        param($s, $e)
        if ($e.Error -or $e.Cancelled) { return }
        $m = [regex]::Match($e.Result, '<sparkle:shortVersionString>([^<]+)<')
        if (-not $m.Success) { return }
        $v = $m.Groups[1].Value.Trim()
        if (-not (Newer-Than $v $version)) { return }
        $script:newer = $v
        $told = ''
        if (Test-Path $toldFile) { $told = (Get-Content $toldFile -Raw).Trim() }
        if ($told -eq $v) { Update-Working; return }
        $script:untold = $v
        Tell-Update
    })
    try { $wc.DownloadStringAsync([uri]$feed) } catch { }
}

$form.Controls.Add($tabs)
$form.Controls.Add($working)
if (Reopen-On) { $l = Last-Chart; if ($l) { $script:current = $l } }
Update-Working
$form.Add_Shown({ [void]$tabs.Focus() })
if ($installed) {
    try {
        [Net.ServicePointManager]::SecurityProtocol =
            [Net.ServicePointManager]::SecurityProtocol -bor 'Tls12'
    } catch { }
    $form.Add_Shown({
        if ([CopyistSparkle]::Load((Sparkle-Dll))) {
            $script:sparkle = [CopyistSparkle]::Start($form, $feed,
                $updateKey, $version)
        }
    })
    $look = New-Object System.Windows.Forms.Timer
    $look.Interval = 20000          # first look 20 seconds in
    $look.Add_Tick({ $look.Interval = 4 * 3600 * 1000; Look-ForUpdate })
    $look.Start()
    $form.Add_Activated({ Tell-Update })
    $form.Add_FormClosed({ $look.Stop(); [CopyistSparkle]::Stop() })
}
[void]$form.ShowDialog()
