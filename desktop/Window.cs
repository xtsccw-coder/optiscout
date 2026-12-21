using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed partial class Window : Form
{
    readonly WebView2 view = new WebView2();
    readonly Process worker = new Process();
    readonly JavaScriptSerializer json = new JavaScriptSerializer();
    readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer { Interval = 250 };
    readonly DateTime deadline = DateTime.UtcNow.AddSeconds(50);
    readonly string data, dropped;
    readonly bool test;
    bool ready, closing, busy, picking;
    Uri origin;
    internal int Result = 1;

    internal Window(EventWaitHandle restore, string folder, bool selfTest)
    {
        test = selfTest;
        dropped = folder;
        data = test ? Path.Combine(Path.GetTempPath(), "Optiscout-Test-" + Guid.NewGuid().ToString("N"))
                    : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Optiscout");
        Directory.CreateDirectory(data);
        Text = "Optiscout";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        AutoScaleMode = AutoScaleMode.Dpi;
        MinimumSize = new Size(500, 420);
        var area = Screen.PrimaryScreen.WorkingArea;
        Size = new Size(Math.Min(1340, area.Width - 40), Math.Min(880, area.Height - 40));
        BackColor = Color.FromArgb(17, 18, 20);
        Controls.Add(new Label { Text = "正在打开 Optiscout…", Dock = DockStyle.Fill,
            TextAlign = ContentAlignment.MiddleCenter, ForeColor = Color.Gainsboro });
        view.Dock = DockStyle.Fill;
        view.DefaultBackgroundColor = BackColor;
        view.AllowExternalDrop = false;
        Controls.Add(view);
        if (test) { Opacity = 0; ShowInTaskbar = false; }
        timer.Tick += (s, e) => {
            if (restore.WaitOne(0))
            {
                if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
                Activate();
            }
            if ((!ready || test) && DateTime.UtcNow > deadline) Fail("窗口加载超时，请重新打开 Optiscout。");
        };
        Shown += Start;
        FormClosing += (s, e) => {
            if (!closing && busy && !test && e.CloseReason == CloseReason.UserClosing &&
                MessageBox.Show(this, "检查还在进行。关闭窗口后，本次检查会在后台继续。仍要关闭吗？",
                    Text, MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.Yes)
            { e.Cancel = true; return; }
            if (!closing && !test) Result = 0;
            closing = true;
            timer.Stop();
        };
        FormClosed += (s, e) => {
            timer.Dispose();
            try { worker.StandardInput.Close(); } catch (InvalidOperationException) { }
            catch (IOException) { }
            worker.Dispose();
        };
    }

    void Fail(string message)
    {
        if (closing) return;
        closing = true;
        if (test) File.WriteAllText(Path.Combine(data, "error.txt"), message);
        else MessageBox.Show(this, message, "Optiscout 无法继续", MessageBoxButtons.OK, MessageBoxIcon.Warning);
        Close();
    }

    bool Local(string url)
    {
        Uri uri;
        return Uri.TryCreate(url, UriKind.Absolute, out uri) && uri.Scheme == origin.Scheme &&
            uri.Host == origin.Host && uri.Port == origin.Port && uri.UserInfo == "" && uri.AbsolutePath == "/";
    }

    async void Start(object sender, EventArgs args)
    {
        try
        {
            timer.Start();
            var start = new ProcessStartInfo(Path.Combine(Launcher.App, @"runtime\python.exe"),
                "-I -B -X utf8 -m optiscout.desktop") {
                WorkingDirectory = Launcher.App, CreateNoWindow = true, UseShellExecute = false,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            if (test) { start.EnvironmentVariables["USERPROFILE"] = data; start.EnvironmentVariables["PATH"] = ""; }
            worker.StartInfo = start;
            worker.Start();
            worker.BeginErrorReadLine();
            var first = await worker.StandardOutput.ReadLineAsync();
            if (closing) return;
            if (first == null) { Fail("本地服务没有启动。请完整解压或重新安装 Optiscout。"); return; }
            var info = json.Deserialize<Dictionary<string, object>>(first);
            if (!info.ContainsKey("port")) { Fail("请检查用户目录下的 .optiscout\\config.local.json。\n" + info["message"]); return; }
            origin = new Uri("http://127.0.0.1:" + (int)info["port"] + "/");
            CoreWebView2Environment.SetLoaderDllFolderPath(Launcher.Lib);
            var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(data, "WebView2"));
            if (closing) return;
            await view.EnsureCoreWebView2Async(env);
            if (closing) return;
            var core = view.CoreWebView2;
            var settings = core.Settings;
            settings.AreHostObjectsAllowed = false;
            settings.IsStatusBarEnabled = false;
            settings.IsPasswordAutosaveEnabled = false;
            settings.IsGeneralAutofillEnabled = false;
            settings.AreDevToolsEnabled = false;
            settings.AreBrowserAcceleratorKeysEnabled = false;
            settings.AreDefaultContextMenusEnabled = false;
            settings.IsSwipeNavigationEnabled = false;
            core.NavigationStarting += (s, e) => { if (!Local(e.Uri)) e.Cancel = true; };
            core.NewWindowRequested += (s, e) => {
                e.Handled = true;
                Uri uri;
                if (e.IsUserInitiated && Uri.TryCreate(e.Uri, UriKind.Absolute, out uri) &&
                    (uri.Scheme == "https" || uri.Scheme == "http") && uri.UserInfo == "" && uri.Host != "")
                {
                    try { Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true }); }
                    catch (Exception) { MessageBox.Show(this, "无法打开默认浏览器。", Text); }
                }
            };
            core.LaunchingExternalUriScheme += (s, e) => { e.Cancel = true; };
            core.DownloadStarting += (s, e) => { e.Cancel = true; };
            core.PermissionRequested += (s, e) => { e.State = CoreWebView2PermissionState.Deny; };
            core.WebMessageReceived += Receive;
            core.ProcessFailed += (s, e) => {
                if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited ||
                    e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited)
                    BeginInvoke(new Action(() => Fail("窗口进程意外结束，请重新打开 Optiscout。")));
            };
            var init = "window.optiscoutDesktop=true;";
            string prefs = Path.Combine(data, "appearance.txt");
            if (File.Exists(prefs))
            {
                var value = File.ReadAllText(prefs);
                if (Regex.IsMatch(value, @"\A(zh|en):(light|dark)\z"))
                {
                    var parts = value.Split(':');
                    init += "localStorage.setItem('os.lang','" + parts[0] + "');localStorage.setItem('os.theme','" + parts[1] + "');";
                }
            }
            await core.AddScriptToExecuteOnDocumentCreatedAsync(init);
            if (closing) return;
            core.Navigate(origin.AbsoluteUri);
            while (!closing)
            {
                string line = await worker.StandardOutput.ReadLineAsync();
                if (closing) return;
                if (line == null) { Fail("本地服务意外退出，请重新打开 Optiscout。"); return; }
                var msg = json.Deserialize<Dictionary<string, object>>(line);
                busy = (string)msg["event"] == "started";
                core.PostWebMessageAsJson(line);
                if ((string)msg["event"] == "error")
                {
                    if (test) { Fail((string)msg["message"]); return; }
                    MessageBox.Show(this, (string)msg["message"], "未完成检查", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                }
            }
        }
        catch (WebView2RuntimeNotFoundException)
        {
            if (test) { Fail("WebView2 unavailable"); return; }
            if (MessageBox.Show(this, "需要 Microsoft Edge WebView2 运行时才能显示窗口。打开微软官方下载页吗？",
                Text, MessageBoxButtons.YesNo, MessageBoxIcon.Information) == DialogResult.Yes)
            {
                try { Process.Start("https://developer.microsoft.com/microsoft-edge/webview2/"); }
                catch (Exception) { MessageBox.Show(this, "请在微软官网下载 Edge WebView2 运行时。", Text); }
            }
            closing = true;
            Close();
        }
        catch (Exception e) { Fail("请检查安装文件和 WebView2 运行时。\n" + e.Message); }
    }

    void Receive(object sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (closing || !Local(e.Source)) return;
        string action;
        try { action = e.TryGetWebMessageAsString(); } catch (Exception) { return; }
        if (action == "ready" && !ready)
        {
            ready = true;
            view.BringToFront();
            view.Focus();
            if (test) BeginInvoke(new Action(SelfTest));
            else if (dropped != null) BeginInvoke(new Action(() => Run("preview", dropped)));
        }
        else if (Regex.IsMatch(action, @"\Aprefs:(zh|en):(light|dark)\z"))
        {
            try { File.WriteAllText(Path.Combine(data, "appearance.txt"), action.Substring(6)); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
        else if (ready && !busy && !picking && (action == "sample" || action == "preview" || action == "analyze"))
        {
            // Run modal UI outside WebView2 callbacks. Never take paths or commands from page content.
            picking = true;
            BeginInvoke(new Action(() => Run(action, null)));
        }
    }

    void Run(string action, string path)
    {
        try
        {
            if (closing || busy) return;
            if (action != "sample")
            {
                if (test && action == "analyze") { Fail("Unexpected online action"); return; }
                if (test) path = Path.Combine(Launcher.App, @"tests\fixtures\sample_project");
                if (path == null) path = FolderPicker.Pick(Handle, action == "analyze");
                if (path == null) return;
                if (action == "analyze" && MessageBox.Show(this,
                    "要联网分析这个项目吗？\n\n" + path +
                    "\n\n将向所配置的模型发送源码片段，并使用公开检索服务，可能消耗额度。默认模型工具可获得完全权限，程序只能在事后检测改动。请只选择可信项目。",
                    "确认联网分析", MessageBoxButtons.YesNo, MessageBoxIcon.Warning,
                    MessageBoxDefaultButton.Button2) != DialogResult.Yes) return;
                action += "\t" + path;
            }
            busy = true;
            var bytes = Encoding.UTF8.GetBytes(action + "\n");
            worker.StandardInput.BaseStream.Write(bytes, 0, bytes.Length);
            worker.StandardInput.BaseStream.Flush();
        }
        catch (Exception e)
        {
            busy = false;
            if (test) Fail(e.Message);
            else MessageBox.Show(this, e.Message, "无法开始检查", MessageBoxButtons.OK, MessageBoxIcon.Warning);
        }
        finally { picking = false; }
    }
}
