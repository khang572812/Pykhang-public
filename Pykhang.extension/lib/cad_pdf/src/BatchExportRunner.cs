using System;
using System.IO;
using System.Windows.Interop;
using Autodesk.Revit.UI;
using Pykhang.CadPdf.UI;

namespace Pykhang.CadPdf;

public static class BatchExportRunner
{
    public static ExportWindow CreateWindow(UIApplication app)
    {
        var doc = app.ActiveUIDocument?.Document ?? throw new InvalidOperationException("Chưa mở project Revit.");
        if (doc.IsFamilyDocument || doc.IsModifiable || doc.IsReadOnly)
            throw new InvalidOperationException("Mở project và kết thúc lệnh đang chạy trước khi xuất.");
        string folder = Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
        try
        {
            string dir = Path.GetDirectoryName(doc.PathName);
            if (Directory.Exists(dir)) folder = dir;
        }
        catch (ArgumentException) { }
        var window = new ExportWindow(ExportCollector.ListSheets(doc), ExportCollector.ListViews(doc),
            ExportCollector.CurrentItem(doc, app.ActiveUIDocument.ActiveView), ExportCollector.ListSheetSets(doc), folder);
        new WindowInteropHelper(window).Owner = app.MainWindowHandle;
        window.WindowStartupLocation = System.Windows.WindowStartupLocation.CenterOwner;
        return window;
    }

    public static ExportReport RunExport(UIApplication app, ExportWindow window)
    {
        var doc = app.ActiveUIDocument?.Document ?? throw new InvalidOperationException("Project đã đóng.");
        if (doc.IsModifiable || doc.IsReadOnly) throw new InvalidOperationException("Project đang bận hoặc chỉ đọc.");
        string error = window.Options?.Validate();
        if (window.Options == null || error != null) throw new InvalidOperationException(error ?? "Chưa chọn bản vẽ.");
        bool pdf = window.Choice == "pdf";
        var progress = new ExportProgress(pdf ? "Xuất PDF" : "Xuất CAD");
        new WindowInteropHelper(progress).Owner = app.MainWindowHandle;
        try
        {
            progress.Show();
            Action<string, int, int, string> update = (phase, i, n, label) => progress.Set(phase, i, n, label);
            return pdf ? ExportPipeline.RunPdf(doc, window.Options, update) : ExportPipeline.RunCad(doc, window.Options, update);
        }
        finally { progress.Finish(); }
    }
}
