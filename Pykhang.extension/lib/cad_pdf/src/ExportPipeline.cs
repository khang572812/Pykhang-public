using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using Autodesk.Revit.DB;

namespace Pykhang.CadPdf;

public static class ExportPipeline
{
	public static ExportReport RunCad(Document doc, ExportOptions opt, Action<string, int, int, string> progress)
	{
		ExportReport exportReport = new ExportReport();
		Stopwatch stopwatch = Stopwatch.StartNew();
		string text = Path.Combine(Path.GetTempPath(), "Pykhang_CAD_" + Guid.NewGuid().ToString("N").Substring(0, 8));
		try
		{
			Directory.CreateDirectory(text);
			Stopwatch stopwatch2 = Stopwatch.StartNew();
			List<SheetPlan> list = RevitDwgExport.Run(doc, opt, text, exportReport, delegate(int i, int n, string s)
			{
				Report(progress, "Revit đang xuất bản vẽ", i, n, s);
			});
			exportReport.MsRevit = stopwatch2.ElapsedMilliseconds;
			if (list.Count == 0)
			{
				exportReport.Errors.Add("Không có bản vẽ nào được Revit xuất thành công.");
				return exportReport;
			}
			List<string> list2 = DwgMerge.Run(list, opt, exportReport, delegate(int i, int n, string s)
			{
				Report(progress, opt.ExplodeBlocks ? "Đang xếp bản vẽ và phá block" : "Đang xếp bản vẽ", i, n, s);
			});
			exportReport.Files.AddRange(list2);
			bool flag = opt.Engine != DwgEngine.NativeOnly;
			if (opt.Engine == DwgEngine.RequireAutoCad && !AcadConsole.Available)
			{
				exportReport.Errors.Add("Không tìm thấy AutoCAD (accoreconsole.exe) trên máy này. Chuyển sang chế độ 'Tự xử lý' hoặc cài AutoCAD rồi chạy lại.");
			}
			else if (flag && AcadConsole.Available && list2.Count > 0)
			{
				Stopwatch stopwatch3 = Stopwatch.StartNew();
				int num = AcadConsole.Certify(list2, opt.AcadAudit, opt.DwgVersion, exportReport, delegate(int i, int c, string s)
				{
					Report(progress, "AutoCAD đang kiểm tra file", i, c, s);
				});
				exportReport.MsAcad = stopwatch3.ElapsedMilliseconds;
				exportReport.EngineUsed = ((num > 0) ? "Nội bộ + AutoCAD" : "Nội bộ");
			}
		}
		catch (Exception ex)
		{
			exportReport.Fail("Xuất CAD", ex);
		}
		finally
		{
			Sweep(text);
			stopwatch.Stop();
			exportReport.ElapsedMs = stopwatch.ElapsedMilliseconds;
		}
		return exportReport;
	}

	public static ExportReport RunPdf(Document doc, ExportOptions opt, Action<string, int, int, string> progress)
	{
		ExportReport exportReport = new ExportReport
		{
			EngineUsed = "Revit PDF"
		};
		Stopwatch stopwatch = Stopwatch.StartNew();
		try
		{
			List<string> collection = RevitPdfExport.Run(doc, opt, exportReport, delegate(int i, int n, string s)
			{
				Report(progress, "Đang xuất PDF", i, n, s);
			});
			exportReport.Files.AddRange(collection);
		}
		catch (Exception ex)
		{
			exportReport.Fail("Xuất PDF", ex);
		}
		finally
		{
			stopwatch.Stop();
			exportReport.ElapsedMs = stopwatch.ElapsedMilliseconds;
		}
		return exportReport;
	}

	private static void Report(Action<string, int, int, string> cb, string phase, int i, int n, string label)
	{
		cb?.Invoke(phase, i, n, label);
	}

	private static void Sweep(string dir)
	{
		try
		{
			if (Directory.Exists(dir))
			{
				Directory.Delete(dir, recursive: true);
			}
		}
		catch (Exception)
		{
		}
	}

	public static string Summary(ExportReport r, bool isPdf)
	{
		StringBuilder stringBuilder = new StringBuilder();
		stringBuilder.AppendLine("Đã xuất: " + r.SheetsDone + " bản vẽ · " + r.Files.Count + " file.");
		stringBuilder.AppendLine("Thời gian: " + ((double)r.ElapsedMs / 1000.0).ToString("F1") + " giây.");
		if (!isPdf)
		{
			stringBuilder.AppendLine("   " + r.Timing());
		}
		if (!isPdf)
		{
			if (r.FramesKept + r.FramesLost > 0)
			{
				stringBuilder.AppendLine("Khung tên: ghép được " + r.FramesKept + ((r.FramesLost > 0) ? (", KHÔNG ghép được " + r.FramesLost) : "") + ".");
			}
			if (r.TrimmedOut > 0)
			{
				stringBuilder.AppendLine("Đã cắt bỏ " + r.TrimmedOut + " nét nằm ngoài khung tên.");
			}
			if (r.OutsideViewports > 0)
			{
				stringBuilder.AppendLine("Đã bỏ " + r.OutsideViewports + " đối tượng nằm ngoài mọi viewport (AutoCAD cũng không hiển thị chúng).");
			}
			if (r.ImgKept + r.ImgLost > 0)
			{
				if (r.ImgKept > 0)
				{
					stringBuilder.AppendLine("Ảnh (logo, ảnh chèn): đã chép " + r.ImgKept + " ảnh ra thư mục \"PYKHANG-anh\" cạnh file — giao bản vẽ thì đem theo cả thư mục này.");
				}
				if (r.ImgLost > 0)
				{
					stringBuilder.AppendLine("Đã bỏ " + r.ImgLost + " đối tượng ảnh không còn tìm thấy file gốc.");
				}
			}
			if (r.XrefBound + r.XrefDead > 0)
			{
				stringBuilder.AppendLine("Link CAD: đã gộp hẳn hình vào bản vẽ " + r.XrefBound + " lượt" + ((r.XrefDead > 0) ? (", KHÔNG tìm thấy file ở " + r.XrefDead + " lượt") : "") + " (không còn tham chiếu ra ngoài).");
			}
			stringBuilder.AppendLine("Phá block: " + r.Exploded + " lần chèn · giữ nguyên " + r.BlocksKept + " (khung tên và phần nền).");
			if (r.ViewsNoCrop > 0)
			{
				stringBuilder.AppendLine("Không có nét bao view ở " + r.ViewsNoCrop + " view — những view này chưa bật vùng cắt (Crop Region) trong Revit.");
			}
			stringBuilder.AppendLine("Bộ xử lý: " + r.EngineUsed + ".");
			if (r.XrefDead > 0 && r.XrefDeadNames.Count > 0)
			{
				stringBuilder.AppendLine();
				stringBuilder.AppendLine("Không tìm thấy file của link CAD: " + string.Join(", ", r.XrefDeadNames.ToArray()) + ((r.XrefDead > r.XrefDeadNames.Count) ? "…" : ""));
				stringBuilder.AppendLine("Những link này đã được bỏ khỏi bản vẽ xuất ra (để lại thì AutoCAD chỉ vẽ ra dòng chữ đường dẫn).");
			}
			if (r.FramesLost > 0)
			{
				stringBuilder.AppendLine();
				stringBuilder.AppendLine("Không dựng lại được khung tên cho: " + string.Join(", ", r.FramesLostNames.ToArray()) + ((r.FramesLost > r.FramesLostNames.Count) ? "…" : ""));
				stringBuilder.AppendLine("Những bản vẽ này vẫn có đủ hình, chỉ thiếu khung.");
			}
		}
		if (r.Files.Count > 0)
		{
			stringBuilder.AppendLine();
			stringBuilder.AppendLine("File:");
			int num = Math.Min(r.Files.Count, 12);
			for (int i = 0; i < num; i++)
			{
				stringBuilder.AppendLine("  • " + Path.GetFileName(r.Files[i]));
			}
			if (r.Files.Count > num)
			{
				stringBuilder.AppendLine("  • … và " + (r.Files.Count - num) + " file nữa.");
			}
		}
		if (r.Errors.Count > 0)
		{
			stringBuilder.AppendLine();
			stringBuilder.AppendLine("Cần xem lại (" + r.Errors.Count + "):");
			int num2 = Math.Min(r.Errors.Count, 10);
			for (int j = 0; j < num2; j++)
			{
				stringBuilder.AppendLine("  • " + r.Errors[j]);
			}
			if (r.Errors.Count > num2)
			{
				stringBuilder.AppendLine("  • … và " + (r.Errors.Count - num2) + " mục nữa.");
			}
		}
		return stringBuilder.ToString();
	}
}
