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
            var core = view.CoreWebView2;
            await WaitFor("document.querySelector('[data-mode=sample]')");
            // 令牌必须已从页面上清除，操作界面必须已启用，选文件夹要能收到结果。
            await WaitFor("!window.optiscoutSession && document.documentElement.classList.contains('desktop')");
            await core.ExecuteScriptAsync("document.querySelector('[data-act=d-pick]').click()");
            await WaitFor("document.querySelector('.nc-target')?.textContent==='sample_project'");
            await CaptureView("start");
            await core.ExecuteScriptAsync("document.querySelector('[data-mode=sample]').click()");
            await WaitFor("document.querySelector('#view')?.textContent.includes('保序去重') && document.querySelectorAll('.mark').length===3");
            await CaptureView("sample");
            await core.ExecuteScriptAsync("document.querySelector('#desktopNew').click();document.querySelector('dialog [data-mode=preview]').click()");
            await WaitFor("document.querySelector('.tab.on')?.dataset.tab==='overview' && document.querySelector('#view')?.textContent.includes('sample_project')");
            await CaptureView("overview");
            if (Local("https://example.invalid/") || Local(origin + "api/runs")) throw new Exception("Navigation filter");
            Result = 0;
            Close();
        }
        catch (Exception e) { Fail(e.Message); }
    }
}
