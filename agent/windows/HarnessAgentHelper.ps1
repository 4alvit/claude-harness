# Harness Device Agent helper for Windows (PowerShell 5.1+ / PowerShell 7 on Windows).
# Speaks bounded line-delimited JSON-RPC on stdin/stdout:
#   request:  {"id": 1, "action": "info", "arguments": {}}
#   response: {"id": 1, "ok": true, "result": {...}, "error": null}
# Background control uses UI Automation patterns first and PostMessage second.
# A window is never activated unless the caller explicitly passes activate:true.
# Nothing except protocol responses is written to stdout.

$ErrorActionPreference = 'Stop'
$script:Utf8 = New-Object System.Text.UTF8Encoding($false)
$script:WriteLock = New-Object object
$script:ElementCache = @{}
$script:Overlay = $null
$script:OverlayVisible = $false
$script:OverlayX = 0
$script:OverlayY = 0
$script:HasOverlay = $false
$script:HasUia = $false
$script:Truncated = $false
$script:MaxScreenshotBytes = 6000000

try {
    [Console]::InputEncoding = $script:Utf8
    [Console]::OutputEncoding = $script:Utf8
} catch { }

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    $script:HasUia = $true
} catch {
    $script:HasUia = $false
}

$nativeSource = @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

public class WindowInfo {
    public long WindowId;
    public int Pid;
    public string Title;
    public string ClassName;
    public int X;
    public int Y;
    public int Width;
    public int Height;
    public bool Visible;
}

public static class Native {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }

    [StructLayout(LayoutKind.Sequential)]
    public struct POINT { public int X; public int Y; }

    [DllImport("user32.dll")] static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowTextW(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassNameW(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern bool PostMessageW(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr SendMessageW(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hwnd, IntPtr hdcBlt, uint nFlags);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool ScreenToClient(IntPtr hWnd, ref POINT lpPoint);
    [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr hWnd, ref POINT lpPoint);
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(POINT Point);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr hwnd, uint gaFlags);

    public static WindowInfo[] ListWindows() {
        var list = new List<WindowInfo>();
        EnumWindows(delegate(IntPtr hWnd, IntPtr lParam) {
            var title = new StringBuilder(1024);
            GetWindowTextW(hWnd, title, title.Capacity);
            var cls = new StringBuilder(256);
            GetClassNameW(hWnd, cls, cls.Capacity);
            uint pid = 0;
            GetWindowThreadProcessId(hWnd, out pid);
            RECT rect;
            if (!GetWindowRect(hWnd, out rect)) return true;
            list.Add(new WindowInfo {
                WindowId = hWnd.ToInt64(), Pid = (int)pid, Title = title.ToString(),
                ClassName = cls.ToString(), X = rect.Left, Y = rect.Top,
                Width = rect.Right - rect.Left, Height = rect.Bottom - rect.Top,
                Visible = IsWindowVisible(hWnd)
            });
            return true;
        }, IntPtr.Zero);
        return list.ToArray();
    }

    public static long MakeLParam(int low, int high) {
        return (long)((((uint)high & 0xFFFFu) << 16) | ((uint)low & 0xFFFFu));
    }

    public static IntPtr PointToLParam(int x, int y) {
        return new IntPtr(MakeLParam(x, y));
    }

    public static IntPtr TopLevelAt(int x, int y) {
        POINT p; p.X = x; p.Y = y;
        IntPtr h = WindowFromPoint(p);
        if (h == IntPtr.Zero) return IntPtr.Zero;
        IntPtr top = GetAncestor(h, 2u);
        return top == IntPtr.Zero ? h : top;
    }
}

public class LineReader {
    readonly Queue<string> lines = new Queue<string>();
    readonly object gate = new object();
    bool closed;

    public LineReader() {
        var thread = new Thread(ReadLoop);
        thread.IsBackground = true;
        thread.Start();
    }

    void ReadLoop() {
        try {
            var reader = new System.IO.StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false));
            string line;
            while ((line = reader.ReadLine()) != null) {
                lock (gate) { lines.Enqueue(line); }
            }
        } catch {
        }
        lock (gate) { closed = true; }
    }

    public string NextLine() {
        lock (gate) {
            if (lines.Count > 0) return lines.Dequeue();
            return null;
        }
    }

    public bool Closed {
        get { lock (gate) { return closed && lines.Count == 0; } }
    }
}
'@
Add-Type -TypeDefinition $nativeSource -ErrorAction Stop

$overlaySource = @'
using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows.Forms;

public class CursorOverlay : Form {
    public CursorOverlay() {
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        TopMost = true;
        StartPosition = FormStartPosition.Manual;
        Size = new Size(34, 34);
        BackColor = Color.Magenta;
        TransparencyKey = Color.Magenta;
        DoubleBuffered = true;
    }

    protected override bool ShowWithoutActivation { get { return true; } }

    protected override CreateParams CreateParams {
        get {
            var cp = base.CreateParams;
            cp.ExStyle |= 0x00000020 | 0x00080000 | 0x00000080 | 0x08000000;
            return cp;
        }
    }

    protected override void OnPaint(PaintEventArgs e) {
        base.OnPaint(e);
        var points = new Point[] {
            new Point(3, 3), new Point(3, 26), new Point(9, 20),
            new Point(13, 30), new Point(18, 28), new Point(14, 19),
            new Point(23, 19)
        };
        using (var brush = new SolidBrush(Color.FromArgb(255, 232, 64)))
        using (var pen = new Pen(Color.Black, 2f)) {
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            e.Graphics.FillPolygon(brush, points);
            e.Graphics.DrawPolygon(pen, points);
        }
    }

    public void ShowAt(int x, int y) {
        Location = new Point(x - 3, y - 3);
        if (!Visible) Show();
        Topmost = true;
        Invalidate();
    }

    public void HideOverlay() {
        if (Visible) Hide();
    }
}
'@

try {
    $formsAssembly = [System.Windows.Forms.Form].Assembly.Location
    $drawingAssembly = [System.Drawing.Bitmap].Assembly.Location
    if ($formsAssembly -and $drawingAssembly) {
        Add-Type -TypeDefinition $overlaySource -ReferencedAssemblies @($formsAssembly, $drawingAssembly) -ErrorAction Stop
        $script:HasOverlay = $true
    }
} catch {
    $script:HasOverlay = $false
}

function Send-Reply($requestId, [bool]$ok, $result, $errorMessage) {
    $payload = [ordered]@{
        id = $requestId
        ok = $ok
        result = $result
        error = $errorMessage
    }
    $json = $payload | ConvertTo-Json -Compress -Depth 20
    [System.Threading.Monitor]::Enter($script:WriteLock)
    try {
        [Console]::Out.WriteLine($json)
        [Console]::Out.Flush()
    } finally {
        [System.Threading.Monitor]::Exit($script:WriteLock)
    }
}

function Get-ProcessNameForPid([int]$processId) {
    try {
        $p = Get-Process -Id $processId -ErrorAction Stop
        return [string]$p.ProcessName
    } catch {
        return ''
    }
}

function Get-WindowList {
    $cache = @{}
    $rows = New-Object System.Collections.ArrayList
    foreach ($info in [Native]::ListWindows()) {
        if (-not $info.Visible) { continue }
        if ($info.Width -le 1 -or $info.Height -le 1) { continue }
        if (-not $info.Title) { continue }
        if (-not $cache.ContainsKey([int]$info.Pid)) {
            $name = Get-ProcessNameForPid ([int]$info.Pid)
            if (-not $name) { $name = [string]$info.ClassName }
            $cache[[int]$info.Pid] = $name
        }
        [void]$rows.Add([ordered]@{
            window_id = [int64]$info.WindowId
            app = $cache[[int]$info.Pid]
            pid = [int]$info.Pid
            title = [string]$info.Title
            x = [int]$info.X
            y = [int]$info.Y
            width = [int]$info.Width
            height = [int]$info.Height
            on_screen = $true
        })
    }
    return $rows.ToArray()
}

function Resolve-Window($arguments) {
    if ($null -ne $arguments.window_id) {
        $id = [int64]$arguments.window_id
        $windows = @(Get-WindowList)
        $match = @($windows | Where-Object { [int64]$_.window_id -eq $id }) | Select-Object -First 1
        if ($null -ne $match) { return $match }
        foreach ($info in [Native]::ListWindows()) {
            if ([int64]$info.WindowId -eq $id) {
                $name = Get-ProcessNameForPid ([int]$info.Pid)
                if (-not $name) { $name = [string]$info.ClassName }
                return [ordered]@{
                    window_id = [int64]$info.WindowId
                    app = $name
                    pid = [int]$info.Pid
                    title = [string]$info.Title
                    x = [int]$info.X
                    y = [int]$info.Y
                    width = [int]$info.Width
                    height = [int]$info.Height
                    on_screen = [bool]$info.Visible
                }
            }
        }
        throw "Target window is not available: window_id=$id"
    }
    if ($null -ne $arguments.app) {
        $name = [string]$arguments.app
        $windows = @(Get-WindowList)
        $matches = @($windows | Where-Object { $_.app -ieq $name -or $_.title -ieq $name })
        if ($matches.Count -eq 0) { throw "No visible window matches app '$name'" }
        if ($matches.Count -gt 1) {
            $fgPid = [uint32]0
            [void][Native]::GetWindowThreadProcessId([Native]::GetForegroundWindow(), [ref]$fgPid)
            $preferred = @($matches | Where-Object { $_.pid -eq [int]$fgPid }) | Select-Object -First 1
            if ($null -ne $preferred) { return $preferred }
        }
        return $matches[0]
    }
    return $null
}

function Get-GlobalPoint($arguments, [int]$x, [int]$y) {
    if ($null -ne $arguments.window_id -or $null -ne $arguments.app) {
        $window = Resolve-Window $arguments
        return [ordered]@{
            x = [int]($window.x + $x)
            y = [int]($window.y + $y)
            window = $window
        }
    }
    return [ordered]@{ x = $x; y = $y; window = $null }
}

function Show-OverlayAt([int]$x, [int]$y) {
    $script:OverlayX = $x
    $script:OverlayY = $y
    if (-not $script:HasOverlay -or $null -eq $script:Overlay) { return }
    try {
        $script:Overlay.ShowAt($x, $y)
        $script:OverlayVisible = $true
        [System.Windows.Forms.Application]::DoEvents()
    } catch {
    }
}

function Resolve-Element([string]$ref) {
    if (-not $script:ElementCache.ContainsKey($ref)) {
        throw 'Unknown or stale element ref; request a fresh ui_tree observation'
    }
    return $script:ElementCache[$ref]
}

function Get-ElementValue($element) {
    try {
        if ($element.Current.IsPassword) { return '<redacted>' }
    } catch { }
    try {
        $pattern = $element.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
        if ($null -ne $pattern) {
            $value = [string]$pattern.Current.Value
            if ($value.Length -gt 500) { $value = $value.Substring(0, 500) }
            return $value
        }
    } catch { }
    return $null
}

function Get-ElementActions($element) {
    $actions = New-Object System.Collections.ArrayList
    try {
        foreach ($pattern in $element.GetSupportedPatterns()) {
            $name = $pattern.ProgrammaticName -replace 'PatternIdentifiers\.Pattern$', ''
            if ($name -match '^(Invoke|Toggle|Value|SelectionItem|ExpandCollapse|Scroll|Selection|Text|RangeValue)$') {
                if (-not $actions.Contains($name)) { [void]$actions.Add($name) }
            }
        }
    } catch { }
    return $actions.ToArray()
}

function Add-UiNode($nodes, $element, [string]$ref, $parentRef, [int]$depth, [int]$maxNodes, [int]$maxDepth) {
    if ($nodes.Count -ge $maxNodes) { $script:Truncated = $true; return }
    try {
        $current = $element.Current
        $role = ''
        try { $role = [string]$current.ControlType.ProgrammaticName -replace '^ControlType\.', '' } catch { }
        $title = ''
        try { $title = [string]$current.Name } catch { }
        if ($title.Length -gt 500) { $title = $title.Substring(0, 500) }
        $identifier = ''
        try { $identifier = [string]$current.AutomationId } catch { }
        if ($identifier.Length -gt 200) { $identifier = $identifier.Substring(0, 200) }
        $enabled = $false
        try { $enabled = [bool]$current.IsEnabled } catch { }
        $focused = $false
        try { $focused = [bool]$current.HasKeyboardFocus } catch { }
        $selected = $false
        try {
            $sp = $element.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
            if ($null -ne $sp) { $selected = [bool]$sp.Current.IsSelected }
        } catch { }
        $bounds = $null
        try {
            $rect = $current.BoundingRectangle
            if (-not [double]::IsInfinity($rect.X) -and -not [double]::IsNaN($rect.X) -and -not [double]::IsInfinity($rect.Y) -and -not [double]::IsNaN($rect.Y)) {
                $bounds = [ordered]@{
                    x = [int][math]::Round($rect.X)
                    y = [int][math]::Round($rect.Y)
                    width = [int][math]::Round($rect.Width)
                    height = [int][math]::Round($rect.Height)
                }
            }
        } catch { }
        [void]$nodes.Add([ordered]@{
            ref = $ref
            parent_ref = $parentRef
            role = $role
            title = $title
            identifier = $identifier
            value = (Get-ElementValue $element)
            enabled = $enabled
            focused = $focused
            selected = $selected
            bounds = $bounds
            actions = @(Get-ElementActions $element)
        })
    } catch {
        return
    }
    if ($depth -ge $maxDepth) { return }
    try {
        $walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
        $child = $walker.GetFirstChild($element)
        $index = 0
        while ($null -ne $child) {
            if ($nodes.Count -ge $maxNodes) { $script:Truncated = $true; break }
            $childRef = "$ref/$index"
            $script:ElementCache[$childRef] = $child
            Add-UiNode $nodes $child $childRef $ref ($depth + 1) $maxNodes $maxDepth
            $index += 1
            try { $child = $walker.GetNextSibling($child) } catch { break }
        }
    } catch { }
}

function Invoke-Info {
    $bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    return [ordered]@{
        platform = 'windows'
        backend = 'windows'
        os_version = [System.Environment]::OSVersion.VersionString
        display = [ordered]@{ width = [int]$bounds.Width; height = [int]$bounds.Height; scale = 1 }
        permissions = [ordered]@{
            accessibility = [bool]$script:HasUia
            uia = [bool]$script:HasUia
            screen_recording = $true
            overlay = [bool]$script:HasOverlay
        }
        capabilities = [ordered]@{
            background_input = $true
            virtual_cursor = [bool]$script:HasOverlay
            ui_tree = [bool]$script:HasUia
            screenshot = $true
            foreground_activation = $true
        }
        limitations = @(
            'PostMessage input is ignored by some applications; prefer UI Automation patterns and refs.',
            'Minimized windows and disconnected sessions may not render for PrintWindow.'
        )
        virtual_cursor = [bool]$script:OverlayVisible
    }
}

function Invoke-ListApps {
    $fgPid = [uint32]0
    [void][Native]::GetWindowThreadProcessId([Native]::GetForegroundWindow(), [ref]$fgPid)
    $apps = New-Object System.Collections.ArrayList
    try {
        $processes = Get-Process | Where-Object { $_.MainWindowTitle } | Sort-Object ProcessName
        foreach ($p in $processes) {
            [void]$apps.Add([ordered]@{
                name = [string]$p.ProcessName
                pid = [int]$p.Id
                active = ([int]$p.Id -eq [int]$fgPid)
                main_window_title = [string]$p.MainWindowTitle
            })
        }
    } catch { }
    return [ordered]@{ apps = [object[]]$apps.ToArray() }
}

function Invoke-ListWindows($arguments) {
    $rows = @(Get-WindowList)
    if ($null -ne $arguments.app) {
        $name = [string]$arguments.app
        $rows = @($rows | Where-Object { $_.app -ieq $name -or $_.title -ieq $name })
    }
    if ($null -ne $arguments.pid) {
        $pidValue = [int]$arguments.pid
        $rows = @($rows | Where-Object { $_.pid -eq $pidValue })
    }
    return [ordered]@{ windows = [object[]]$rows }
}

function Invoke-Screenshot($arguments) {
    if ($null -ne $arguments.window_id -or $null -ne $arguments.app) {
        $window = Resolve-Window $arguments
        $width = [int]$window.width
        $height = [int]$window.height
        if ($width -lt 2 -or $height -lt 2) { throw 'Target window has unusable dimensions' }
        $hwnd = [IntPtr]([int64]$window.window_id)
        $captured = $false
        foreach ($flag in @(2, 0)) {
            $bitmap = New-Object System.Drawing.Bitmap($width, $height, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
            $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
            $hdc = $graphics.GetHdc()
            try {
                $captured = [Native]::PrintWindow($hwnd, $hdc, [uint32]$flag)
            } finally {
                $graphics.ReleaseHdc($hdc)
                $graphics.Dispose()
            }
            if ($captured) { break }
            $bitmap.Dispose()
        }
        if (-not $captured) { throw 'PrintWindow could not capture the target window' }
        $windowIdValue = [int64]$window.window_id
        $coordinateSpace = 'window_pixels'
    } else {
        $bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
        $width = [int]$bounds.Width
        $height = [int]$bounds.Height
        if ($width -lt 2 -or $height -lt 2) { throw 'Display dimensions are unavailable' }
        $bitmap = New-Object System.Drawing.Bitmap($width, $height, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
        try {
            $graphics.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)
        } finally {
            $graphics.Dispose()
        }
        $windowIdValue = $null
        $coordinateSpace = 'screen_pixels'
    }
    $stream = New-Object System.IO.MemoryStream
    try {
        $bitmap.Save($stream, [System.Drawing.Imaging.ImageFormat]::Png)
        $bytes = $stream.ToArray()
    } finally {
        $stream.Dispose()
        $bitmap.Dispose()
    }
    if ($bytes.Length -gt $script:MaxScreenshotBytes) {
        throw 'Screenshot exceeds the wire size limit'
    }
    return [ordered]@{
        png_base64 = [Convert]::ToBase64String($bytes)
        width = $width
        height = $height
        window_id = $windowIdValue
        coordinate_space = $coordinateSpace
        untrusted_content = $true
    }
}

function Invoke-UiTree($arguments) {
    if (-not $script:HasUia) { throw 'UI Automation is not available on this system' }
    $window = Resolve-Window $arguments
    if ($null -eq $window) { throw 'ui_tree requires window_id or app' }
    $hwnd = [IntPtr]([int64]$window.window_id)
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
    if ($null -eq $root) { throw 'UI Automation could not access the target window' }
    $maxNodes = if ($null -ne $arguments.max_nodes) { [int]$arguments.max_nodes } else { 300 }
    $maxDepth = if ($null -ne $arguments.max_depth) { [int]$arguments.max_depth } else { 8 }
    $script:ElementCache = @{}
    $baseRef = "w$($window.window_id)"
    $script:ElementCache[$baseRef] = $root
    $script:Truncated = $false
    $nodes = New-Object System.Collections.ArrayList
    Add-UiNode $nodes $root $baseRef $null 0 $maxNodes $maxDepth
    return [ordered]@{
        window_id = [int64]$window.window_id
        app = [string]$window.app
        pid = [int]$window.pid
        title = [string]$window.title
        untrusted_content = $true
        truncated = [bool]$script:Truncated
        nodes = [object[]]$nodes.ToArray()
    }
}

function Invoke-ElementPattern($element, $arguments) {
    $button = if ($null -ne $arguments.button) { [string]$arguments.button } else { 'left' }
    if ($button -ne 'left') {
        throw 'Element refs only support the default left click; use coordinates for other buttons'
    }
    try {
        $pattern = $element.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
        if ($null -ne $pattern) { $pattern.Invoke(); return 'uia_invoke' }
    } catch { }
    try {
        $pattern = $element.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
        if ($null -ne $pattern) { $pattern.Select(); return 'uia_selection_item' }
    } catch { }
    try {
        $pattern = $element.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
        if ($null -ne $pattern) { $pattern.Toggle(); return 'uia_toggle' }
    } catch { }
    try {
        $pattern = $element.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern)
        if ($null -ne $pattern) { $pattern.Expand(); return 'uia_expand_collapse' }
    } catch { }
    throw 'Target element has no supported UI Automation action; use a fresh ui_tree or coordinates'
}

function Invoke-Click($arguments) {
    if ($null -ne $arguments.ref) {
        $element = Resolve-Element ([string]$arguments.ref)
        $method = Invoke-ElementPattern $element $arguments
        return [ordered]@{
            method = $method
            element_ref = [string]$arguments.ref
            dispatch_state = 'dispatched'
        }
    }
    $global = Get-GlobalPoint $arguments ([int]$arguments.x) ([int]$arguments.y)
    $gx = [int]$global.x
    $gy = [int]$global.y
    if ($null -ne $global.window) {
        $targetHwnd = [IntPtr]([int64]$global.window.window_id)
        $coordinateSpace = 'window_pixels'
    } else {
        $targetHwnd = [Native]::TopLevelAt($gx, $gy)
        $coordinateSpace = 'screen_pixels'
    }
    if ($null -eq $targetHwnd -or $targetHwnd -eq [IntPtr]::Zero) {
        throw 'No target window at the requested coordinates'
    }
    if ($arguments.activate -eq $true) {
        [void][Native]::ShowWindow($targetHwnd, 9)
        [void][Native]::SetForegroundWindow($targetHwnd)
    }
    Show-OverlayAt $gx $gy
    $point = New-Object 'Native+POINT'
    $point.X = $gx
    $point.Y = $gy
    [void][Native]::ScreenToClient($targetHwnd, [ref]$point)
    $lparam = [Native]::PointToLParam($point.X, $point.Y)
    $button = if ($null -ne $arguments.button) { [string]$arguments.button } else { 'left' }
    switch ($button) {
        'left'   { $down = [uint32]0x0201; $up = [uint32]0x0202; $downW = [int64]1; $upW = [int64]0 }
        'right'  { $down = [uint32]0x0204; $up = [uint32]0x0205; $downW = [int64]2; $upW = [int64]0 }
        'middle' { $down = [uint32]0x0207; $up = [uint32]0x0208; $downW = [int64]16; $upW = [int64]0 }
        default  { throw "Unsupported mouse button: $button" }
    }
    $count = if ($null -ne $arguments.count) { [int]$arguments.count } else { 1 }
    for ($i = 0; $i -lt $count; $i++) {
        if (-not [Native]::PostMessageW($targetHwnd, $down, [IntPtr]$downW, $lparam)) {
            throw 'PostMessage failed before dispatching the click'
        }
        [void][Native]::PostMessageW($targetHwnd, $up, [IntPtr]$upW, $lparam)
    }
    return [ordered]@{
        method = 'postmessage'
        window_id = $targetHwnd.ToInt64()
        button = $button
        count = $count
        coordinate_space = $coordinateSpace
        dispatch_state = 'dispatched'
    }
}

function Invoke-Move($arguments) {
    $global = Get-GlobalPoint $arguments ([int]$arguments.x) ([int]$arguments.y)
    Show-OverlayAt ([int]$global.x) ([int]$global.y)
    return [ordered]@{
        cursor = [ordered]@{
            x = [int]$global.x
            y = [int]$global.y
            visible = [bool]$script:OverlayVisible
        }
    }
}

function Invoke-Type($arguments) {
    $text = [string]$arguments.text
    if ($arguments.replace -eq $true -and $null -eq $arguments.ref) {
        throw 'replace requires an element ref'
    }
    if ($null -ne $arguments.ref) {
        $element = Resolve-Element ([string]$arguments.ref)
        if ($arguments.replace -eq $true) {
            try {
                $pattern = $element.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
                if ($null -eq $pattern) { throw 'unsupported' }
                $pattern.SetValue($text)
            } catch {
                throw 'Target element does not support ValuePattern for replace'
            }
            return [ordered]@{
                method = 'uia_value_pattern'
                element_ref = [string]$arguments.ref
                dispatch_state = 'dispatched'
            }
        }
        try { $element.SetFocus() } catch { throw 'Could not focus the target element' }
        $hwnd = [IntPtr]([int64]$element.Current.NativeWindowHandle)
        if ($hwnd -eq [IntPtr]::Zero) { $hwnd = [Native]::GetForegroundWindow() }
    } elseif ($null -ne $arguments.window_id -or $null -ne $arguments.app) {
        $window = Resolve-Window $arguments
        $hwnd = [IntPtr]([int64]$window.window_id)
    } else {
        $hwnd = [Native]::GetForegroundWindow()
    }
    if ($null -eq $hwnd -or $hwnd -eq [IntPtr]::Zero) { throw 'No target window for text input' }
    $characters = 0
    foreach ($ch in $text.ToCharArray()) {
        $code = [int][char]$ch
        if ($code -eq 10) { $code = 13 }
        if (-not [Native]::PostMessageW($hwnd, [uint32]0x0102, [IntPtr]$code, [IntPtr]1)) {
            throw 'PostMessage failed before dispatching text input'
        }
        $characters += 1
    }
    return [ordered]@{
        method = 'postmessage_wm_char'
        characters = $characters
        dispatch_state = 'dispatched'
    }
}

function Resolve-VirtualKey([string]$token) {
    $t = $token.ToLowerInvariant()
    $named = @{
        'return' = 0x0D; 'enter' = 0x0D; 'tab' = 0x09; 'escape' = 0x1B; 'esc' = 0x1B
        'space' = 0x20; 'backspace' = 0x08; 'back' = 0x08; 'delete' = 0x2E; 'del' = 0x2E
        'insert' = 0x2D; 'left' = 0x25; 'up' = 0x26; 'right' = 0x27; 'down' = 0x28
        'home' = 0x24; 'end' = 0x23; 'pageup' = 0x21; 'pagedown' = 0x22; 'prior' = 0x21
        'next' = 0x22; 'plus' = 0xBB; 'minus' = 0xBD; 'comma' = 0xBC; 'period' = 0xBE
        'slash' = 0xBF; 'semicolon' = 0xBA; 'apostrophe' = 0xDE; 'backtick' = 0xC0
        '[' = 0xDB; ']' = 0xDD
    }
    if ($named.ContainsKey($t)) { return [int]$named[$t] }
    if ($t -match '^f([1-9]|1[0-2])$') { return 0x70 + ([int]$Matches[1] - 1) }
    if ($t.Length -eq 1) {
        $c = $t.ToUpperInvariant()[0]
        if ([char]::IsLetterOrDigit($c)) { return [int]$c }
    }
    throw "Unsupported key token: $token"
}

function Resolve-Modifier([string]$token) {
    $t = $token.ToLowerInvariant()
    if ($t -eq 'ctrl' -or $t -eq 'control') { return 0x11 }
    if ($t -eq 'alt' -or $t -eq 'option' -or $t -eq 'menu') { return 0x12 }
    if ($t -eq 'shift') { return 0x10 }
    if ($t -eq 'win' -or $t -eq 'cmd' -or $t -eq 'command' -or $t -eq 'meta' -or $t -eq 'super') { return 0x5B }
    return 0
}

function Invoke-Key($arguments) {
    $parts = @(([string]$arguments.keys) -split '\+' | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne '' })
    if ($parts.Count -eq 0) { throw 'keys is empty' }
    $keyToken = $parts[$parts.Count - 1]
    $modTokens = @()
    if ($parts.Count -gt 1) { $modTokens = $parts[0..($parts.Count - 2)] }
    $vk = Resolve-VirtualKey $keyToken
    $mods = New-Object System.Collections.ArrayList
    foreach ($m in $modTokens) {
        $mvk = Resolve-Modifier $m
        if ($mvk -eq 0) { throw "Unsupported modifier: $m" }
        [void]$mods.Add($mvk)
    }
    if ($null -ne $arguments.window_id -or $null -ne $arguments.app) {
        $window = Resolve-Window $arguments
        $hwnd = [IntPtr]([int64]$window.window_id)
    } else {
        $hwnd = [Native]::GetForegroundWindow()
    }
    if ($null -eq $hwnd -or $hwnd -eq [IntPtr]::Zero) { throw 'No target window for key input' }
    $useSys = ($mods -contains 0x12)
    $downMsg = if ($useSys) { [uint32]0x0104 } else { [uint32]0x0100 }
    $upMsg = if ($useSys) { [uint32]0x0105 } else { [uint32]0x0101 }
    $downL = [IntPtr]1
    $upL = [IntPtr]([int64]3221225473)
    foreach ($mvk in $mods) {
        if (-not [Native]::PostMessageW($hwnd, $downMsg, [IntPtr]$mvk, $downL)) {
            throw 'PostMessage failed before dispatching keys'
        }
    }
    if (-not [Native]::PostMessageW($hwnd, $downMsg, [IntPtr]$vk, $downL)) {
        throw 'PostMessage failed before dispatching key'
    }
    [void][Native]::PostMessageW($hwnd, $upMsg, [IntPtr]$vk, $upL)
    for ($i = $mods.Count - 1; $i -ge 0; $i--) {
        [void][Native]::PostMessageW($hwnd, $upMsg, [IntPtr]$mods[$i], $upL)
    }
    return [ordered]@{
        method = 'postmessage'
        keys = [string]$arguments.keys
        dispatch_state = 'dispatched'
    }
}

function Invoke-Scroll($arguments) {
    $global = Get-GlobalPoint $arguments ([int]$arguments.x) ([int]$arguments.y)
    $gx = [int]$global.x
    $gy = [int]$global.y
    if ($null -ne $global.window) {
        $hwnd = [IntPtr]([int64]$global.window.window_id)
    } else {
        $hwnd = [Native]::TopLevelAt($gx, $gy)
    }
    if ($null -eq $hwnd -or $hwnd -eq [IntPtr]::Zero) { throw 'No target window for scroll' }
    Show-OverlayAt $gx $gy
    $dy = if ($null -ne $arguments.delta_y) { [int]$arguments.delta_y } else { 0 }
    $dx = if ($null -ne $arguments.delta_x) { [int]$arguments.delta_x } else { 0 }
    $steps = 0
    $lp = [Native]::PointToLParam($gx, $gy)
    if ($dy -ne 0) {
        $count = [math]::Min(20, [math]::Max(1, [int][math]::Ceiling([math]::Abs($dy) / 120.0)))
        $delta = if ($dy -gt 0) { 120 } else { -120 }
        $wp = [Native]::PointToLParam(0, $delta)
        for ($i = 0; $i -lt $count; $i++) {
            if (-not [Native]::PostMessageW($hwnd, [uint32]0x020A, $wp, $lp)) {
                throw 'PostMessage failed before dispatching scroll'
            }
            $steps += 1
        }
    }
    if ($dx -ne 0) {
        $count = [math]::Min(20, [math]::Max(1, [int][math]::Ceiling([math]::Abs($dx) / 120.0)))
        $delta = if ($dx -gt 0) { 120 } else { -120 }
        $wp = [Native]::PointToLParam(0, $delta)
        for ($i = 0; $i -lt $count; $i++) {
            if (-not [Native]::PostMessageW($hwnd, [uint32]0x020E, $wp, $lp)) {
                throw 'PostMessage failed before dispatching horizontal scroll'
            }
            $steps += 1
        }
    }
    return [ordered]@{
        method = 'postmessage_wheel'
        steps = $steps
        dispatch_state = 'dispatched'
    }
}

function Invoke-Drag($arguments) {
    $from = @($arguments.from)
    $to = @($arguments.to)
    $fromGlobal = Get-GlobalPoint $arguments ([int]$from[0]) ([int]$from[1])
    $toGlobal = Get-GlobalPoint $arguments ([int]$to[0]) ([int]$to[1])
    if ($null -ne $fromGlobal.window) {
        $hwnd = [IntPtr]([int64]$fromGlobal.window.window_id)
    } else {
        $hwnd = [Native]::TopLevelAt([int]$fromGlobal.x, [int]$fromGlobal.y)
    }
    if ($null -eq $hwnd -or $hwnd -eq [IntPtr]::Zero) { throw 'No target window for drag' }
    Show-OverlayAt ([int]$fromGlobal.x) ([int]$fromGlobal.y)
    $point = New-Object 'Native+POINT'
    $point.X = [int]$fromGlobal.x
    $point.Y = [int]$fromGlobal.y
    [void][Native]::ScreenToClient($hwnd, [ref]$point)
    $startParam = [Native]::PointToLParam($point.X, $point.Y)
    if (-not [Native]::PostMessageW($hwnd, [uint32]0x0201, [IntPtr]1, $startParam)) {
        throw 'PostMessage failed before dispatching drag'
    }
    $duration = if ($null -ne $arguments.duration_ms) { [int]$arguments.duration_ms } else { 300 }
    $stepCount = [math]::Max(4, [math]::Min(30, [int]($duration / 20)))
    for ($i = 1; $i -le $stepCount; $i++) {
        $qx = [int]([int]$fromGlobal.x + ([int]$toGlobal.x - [int]$fromGlobal.x) * $i / $stepCount)
        $qy = [int]([int]$fromGlobal.y + ([int]$toGlobal.y - [int]$fromGlobal.y) * $i / $stepCount)
        $pt = New-Object 'Native+POINT'
        $pt.X = $qx
        $pt.Y = $qy
        [void][Native]::ScreenToClient($hwnd, [ref]$pt)
        [void][Native]::PostMessageW($hwnd, [uint32]0x0200, [IntPtr]1, [Native]::PointToLParam($pt.X, $pt.Y))
        Start-Sleep -Milliseconds ([math]::Max(5, [int]($duration / $stepCount)))
    }
    Show-OverlayAt ([int]$toGlobal.x) ([int]$toGlobal.y)
    $endPoint = New-Object 'Native+POINT'
    $endPoint.X = [int]$toGlobal.x
    $endPoint.Y = [int]$toGlobal.y
    [void][Native]::ScreenToClient($hwnd, [ref]$endPoint)
    $endParam = [Native]::PointToLParam($endPoint.X, $endPoint.Y)
    [void][Native]::PostMessageW($hwnd, [uint32]0x0202, [IntPtr]0, $endParam)
    return [ordered]@{
        method = 'postmessage_drag'
        steps = $stepCount
        dispatch_state = 'dispatched'
    }
}

function Invoke-SetValue($arguments) {
    $element = Resolve-Element ([string]$arguments.ref)
    try {
        $pattern = $element.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
        if ($null -eq $pattern) { throw 'unsupported' }
        $pattern.SetValue([string]$arguments.value)
    } catch {
        throw 'Target element does not support ValuePattern'
    }
    return [ordered]@{
        method = 'uia_value_pattern'
        element_ref = [string]$arguments.ref
        dispatch_state = 'dispatched'
    }
}

function Invoke-LaunchApp($arguments) {
    $target = [string]$arguments.target
    try {
        $process = Start-Process -FilePath $target -PassThru -ErrorAction Stop
    } catch {
        throw "Could not launch target: $($_.Exception.Message)"
    }
    $processId = $null
    if ($null -ne $process) { $processId = [int]$process.Id }
    return [ordered]@{
        method = 'start_process'
        pid = $processId
        dispatch_state = 'dispatched'
    }
}

function Invoke-OpenUrl($arguments) {
    $url = [string]$arguments.url
    try {
        if ($null -ne $arguments.app) {
            $process = Start-Process -FilePath ([string]$arguments.app) -ArgumentList @($url) -PassThru -ErrorAction Stop
        } else {
            $process = Start-Process -FilePath $url -PassThru -ErrorAction Stop
        }
    } catch {
        throw "Could not open URL: $($_.Exception.Message)"
    }
    $processId = $null
    if ($null -ne $process) { $processId = [int]$process.Id }
    return [ordered]@{
        method = 'start_process'
        pid = $processId
        dispatch_state = 'dispatched'
    }
}

function Invoke-Cursor($arguments) {
    $visible = [bool]$arguments.visible
    if ($visible) {
        Show-OverlayAt $script:OverlayX $script:OverlayY
    } elseif ($script:HasOverlay -and $null -ne $script:Overlay) {
        try {
            $script:Overlay.HideOverlay()
            [System.Windows.Forms.Application]::DoEvents()
        } catch { }
        $script:OverlayVisible = $false
    }
    return [ordered]@{ cursor = [ordered]@{ visible = [bool]$script:OverlayVisible } }
}

function Invoke-Request([string]$line) {
    $requestId = $null
    try {
        if ($line.Length -gt 12000000) { throw 'Request exceeds the line limit' }
        $request = $line | ConvertFrom-Json
        if ($null -eq $request) { throw 'Invalid JSON request' }
        $requestId = $request.id
        $action = [string]$request.action
        $arguments = $request.arguments
        if ($null -eq $arguments) { $arguments = [pscustomobject]@{} }
        switch ($action) {
            'info' { $result = Invoke-Info }
            'list_apps' { $result = Invoke-ListApps }
            'list_windows' { $result = Invoke-ListWindows $arguments }
            'screenshot' { $result = Invoke-Screenshot $arguments }
            'ui_tree' { $result = Invoke-UiTree $arguments }
            'click' { $result = Invoke-Click $arguments }
            'move' { $result = Invoke-Move $arguments }
            'type' { $result = Invoke-Type $arguments }
            'key' { $result = Invoke-Key $arguments }
            'scroll' { $result = Invoke-Scroll $arguments }
            'drag' { $result = Invoke-Drag $arguments }
            'set_value' { $result = Invoke-SetValue $arguments }
            'launch_app' { $result = Invoke-LaunchApp $arguments }
            'open_url' { $result = Invoke-OpenUrl $arguments }
            'cursor' { $result = Invoke-Cursor $arguments }
            default { throw "Unknown action: $action" }
        }
        Send-Reply $requestId $true $result $null
    } catch {
        $message = [string]$_.Exception.Message
        if (-not $message) { $message = 'Windows helper operation failed' }
        if ($message.Length -gt 2000) { $message = $message.Substring(0, 2000) }
        Send-Reply $requestId $false $null $message
    }
}

if ($script:HasOverlay) {
    try {
        $script:Overlay = New-Object CursorOverlay
    } catch {
        $script:Overlay = $null
        $script:HasOverlay = $false
    }
}

$reader = New-Object LineReader
while ($true) {
    $line = $reader.NextLine()
    if ($null -ne $line) {
        if ($line.Trim().Length -gt 0) { Invoke-Request $line }
        continue
    }
    if ($reader.Closed) { break }
    if ($script:HasOverlay) {
        try { [System.Windows.Forms.Application]::DoEvents() } catch { }
    }
    Start-Sleep -Milliseconds 10
}
