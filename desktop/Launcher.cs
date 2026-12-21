using System;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

internal static class Launcher
{
    internal static readonly string App = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "app");
    internal static readonly string Lib = Path.Combine(App, "desktop");

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Run(EventWaitHandle restore, string folder, bool test)
    {
        using (var form = new Window(restore, folder, test))
        {
            Application.Run(form);
            return form.Result;
        }
    }

    [STAThread]
    static int Main(string[] args)
    {
        bool test = args.Length == 1 && args[0] == "--self-test";
        try
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            string folder = null;
            if (args.Length > 0 && !test)
            {
                if (args.Length != 1 || !Directory.Exists(args[0]))
                    throw new ArgumentException("请拖入一个项目文件夹，或直接双击 Optiscout.exe。");
                folder = Path.GetFullPath(args[0]);
            }
            foreach (string name in new[] { "desktop.json", @"runtime\python.exe", @"optiscout\desktop.py",
                @"desktop\Microsoft.Web.WebView2.Core.dll", @"desktop\Microsoft.Web.WebView2.WinForms.dll",
                @"desktop\WebView2Loader.dll" })
                if (!File.Exists(Path.Combine(App, name)))
                    throw new FileNotFoundException("缺少程序文件。请完整解压 ZIP，保留 Optiscout.exe 旁边的 app 文件夹，或重新安装。");
            AppDomain.CurrentDomain.AssemblyResolve += (s, e) => {
                var name = new AssemblyName(e.Name).Name;
                if (name != "Microsoft.Web.WebView2.Core" && name != "Microsoft.Web.WebView2.WinForms") return null;
                return Assembly.LoadFrom(Path.Combine(Lib, name + ".dll"));
            };
            string key;
            using (var hash = SHA256.Create())
                key = BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(App.ToUpperInvariant())));
            if (test || folder != null) key += Guid.NewGuid().ToString("N");
            bool first;
            using (var restore = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\Optiscout-" + key, out first))
            {
                if (!first) { restore.Set(); return 0; }
                return Run(restore, folder, test);
            }
        }
        catch (Exception e)
        {
            if (!test) MessageBox.Show(e.Message, "Optiscout 无法启动", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return 1;
        }
    }
}
