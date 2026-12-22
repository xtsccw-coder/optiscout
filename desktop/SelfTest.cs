using System;
using System.IO;
using System.Threading.Tasks;
using Microsoft.Web.WebView2.Core;

internal sealed partial class Window
{
    async Task WaitFor(string condition)
    {
        while (!closing)
        {
            if (!busy && await view.CoreWebView2.ExecuteScriptAsync("!!(" + condition + ")") == "true") return;
            await Task.Delay(150);
        }
        throw new OperationCanceledException();
    }

    async Task ClickControl(string selector)
    {
        // DOM click() bypasses hit testing. Fail if a canvas or overlay covers the control.
        string script = "(() => { const el = document.querySelector(" + json.Serialize(selector) + ");" +
            "if (!el || el.disabled) return false; el.scrollIntoView({block:'center'});" +
            "const r = el.getBoundingClientRect(); const hit = document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);" +
            "if (!el.contains(hit)) return false; hit.click(); return true; })()";
        if (await view.CoreWebView2.ExecuteScriptAsync(script) != "true")
            throw new Exception("Control not clickable: " + selector);
    }

    async Task CaptureView(string name)
    {
        await Task.Delay(250);
        using (var file = File.Create(Path.Combine(data, name + ".png")))
            await view.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, file);
    }

    async void SelfTest()
    {
        try
        {
            await WaitFor("document.querySelector('[data-mode=sample]')");
            // 令牌必须已从页面上清除，操作界面必须已启用，选文件夹要能收到结果。
            await WaitFor("!window.optiscoutSession && document.documentElement.classList.contains('desktop')");
            await ClickControl("[data-act=d-pick]");
            await WaitFor("document.querySelector('.nc-target')?.textContent==='sample_project'");
            await CaptureView("start");
            await ClickControl("[data-mode=sample]");
            await WaitFor("document.querySelector('#view')?.textContent.includes('保序去重') && document.querySelectorAll('.mark').length===3");
            await CaptureView("sample");
            await ClickControl("#desktopNew");
            await ClickControl("dialog [data-mode=preview]");
            await WaitFor("document.querySelector('.tab.on')?.dataset.tab==='overview' && document.querySelector('#view')?.textContent.includes('sample_project')");
            await CaptureView("overview");
            if (Local("https://example.invalid/") || Local(origin + "api/runs")) throw new Exception("Navigation filter");
            Result = 0;
            Close();
        }
        catch (Exception e) { Fail(e.Message); }
    }
}
