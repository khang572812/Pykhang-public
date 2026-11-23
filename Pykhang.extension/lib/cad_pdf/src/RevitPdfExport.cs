using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Autodesk.Revit.DB;

namespace Pykhang.CadPdf;

public static class RevitPdfExport
{
	public static bool Supported => true;

	public static List<string> Run(Document doc, VieExportOptions opt, ExportReport report, Action<int, int, string> progress)
	{
		List<string> list = new List<string>();
		List<ExportItem> list2 = opt.Items.OrderBy((ExportItem i) => i.Order).ToList();
		if (list2.Count == 0)
		{
			return list;
		}
		if (opt.PdfCombine)
		{
			string name = ExportItem.Sanitize(opt.PdfPrefix + (string.IsNullOrWhiteSpace(opt.PdfCombinedName) ? "PYKHANG_BanVe" : opt.PdfCombinedName.Trim()) + opt.PdfSuffix);
			name = Free(opt.OutputFolder, name, new HashSet<string>(StringComparer.OrdinalIgnoreCase));
			progress?.Invoke(1, 1, name);
			try
			{
				PDFExportOptions pDFExportOptions = Build(opt);
				pDFExportOptions.Combine = true;
				pDFExportOptions.FileName = name;
				List<ElementId> viewIds = list2.Select((ExportItem i) => i.Id).ToList();
				if (doc.Export(opt.OutputFolder, viewIds, pDFExportOptions))
				{
					string text = Path.Combine(opt.OutputFolder, name + ".pdf");
					if (File.Exists(text))
					{
						list.Add(text);
					}
					report.SheetsDone += list2.Count;
				}
				else
				{
					report.Errors.Add(Why("file PDF gộp"));
				}
			}
			catch (Exception ex)
			{
				report.Fail("PDF gộp", ex);
			}
			return list;
		}
		HashSet<string> used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
		for (int num = 0; num < list2.Count; num++)
		{
			ExportItem exportItem = list2[num];
			progress?.Invoke(num + 1, list2.Count, exportItem.SafeFileName);
			try
			{
				string name2 = ExportItem.Sanitize(opt.PdfPrefix + exportItem.SafeFileName + opt.PdfSuffix);
				name2 = Free(opt.OutputFolder, name2, used);
				PDFExportOptions pDFExportOptions2 = Build(opt);
				pDFExportOptions2.Combine = true;
				pDFExportOptions2.FileName = name2;
				if (doc.Export(opt.OutputFolder, new List<ElementId> { exportItem.Id }, pDFExportOptions2))
				{
					string text2 = Path.Combine(opt.OutputFolder, name2 + ".pdf");
					if (File.Exists(text2))
					{
						list.Add(text2);
					}
					report.SheetsDone++;
				}
				else
				{
					report.Errors.Add(exportItem.SafeFileName + ": " + Why("bản vẽ này"));
				}
			}
			catch (Exception ex2)
			{
				report.Fail(exportItem.SafeFileName, ex2);
			}
		}
		return list;
	}

	private static PDFExportOptions Build(VieExportOptions opt)
	{
		PDFExportOptions pDFExportOptions = new PDFExportOptions();
		pDFExportOptions.ColorDepth = ((opt.PdfInk != 2) ? ((opt.PdfInk == 1) ? ColorDepthType.GrayScale : ColorDepthType.Color) : ColorDepthType.BlackLine);
		pDFExportOptions.ExportQuality = Dpi(opt.PdfDpi);
		pDFExportOptions.RasterQuality = Raster(opt.PdfRaster);
		pDFExportOptions.PaperFormat = Paper(opt.PdfPaper);
		if (opt.PdfOrient == 1)
		{
			pDFExportOptions.PaperOrientation = PageOrientationType.Landscape;
		}
		else if (opt.PdfOrient == 2)
		{
			pDFExportOptions.PaperOrientation = PageOrientationType.Portrait;
		}
		pDFExportOptions.ZoomType = ZoomType.Zoom;
		pDFExportOptions.ZoomPercentage = 100;
		pDFExportOptions.AlwaysUseRaster = false;
		pDFExportOptions.HideCropBoundaries = opt.PdfHideCropBoundaries;
		pDFExportOptions.HideScopeBoxes = opt.PdfHideScopeBoxes;
		pDFExportOptions.HideReferencePlane = opt.PdfHideRefPlanes;
		pDFExportOptions.HideUnreferencedViewTags = opt.PdfHideUnrefTags;
		pDFExportOptions.MaskCoincidentLines = opt.PdfMaskCoincidentLines;
		pDFExportOptions.ViewLinksInBlue = false;
		pDFExportOptions.StopOnError = false;
		return pDFExportOptions;
	}

	private static RasterQualityType Raster(int i)
	{
		return i switch
		{
			1 => RasterQualityType.High, 
			2 => RasterQualityType.Medium, 
			3 => RasterQualityType.Low, 
			_ => RasterQualityType.Presentation, 
		};
	}

	private static ExportPaperFormat Paper(string s)
	{
		return (s ?? string.Empty).Trim().ToUpperInvariant() switch
		{
			"A0" => ExportPaperFormat.ISO_A0, 
			"A1" => ExportPaperFormat.ISO_A1, 
			"A2" => ExportPaperFormat.ISO_A2, 
			"A3" => ExportPaperFormat.ISO_A3, 
			"A4" => ExportPaperFormat.ISO_A4, 
			_ => ExportPaperFormat.Default, 
		};
	}

	private static PDFExportQualityType Dpi(int dpi)
	{
		if (dpi >= 1200)
		{
			return PDFExportQualityType.DPI1200;
		}
		if (dpi >= 600)
		{
			return PDFExportQualityType.DPI600;
		}
		if (dpi >= 300)
		{
			return PDFExportQualityType.DPI300;
		}
		return PDFExportQualityType.DPI72;
	}

	private static string Why(string what)
	{
		return "Revit không xuất được " + what + ". Ba nguyên nhân thường gặp: (1) file PDF cùng tên đang mở trong máy đọc PDF — đóng lại rồi chạy lại; (2) thư mục xuất không có quyền ghi hoặc đang đồng bộ Dropbox/OneDrive; (3) khổ giấy đã chọn không chứa nổi khung tên của sheet — để \"Theo khổ của sheet\".";
	}

	private static string Free(string folder, string name, HashSet<string> used)
	{
		string text = name;
		int num = 2;
		while (used.Contains(text) || File.Exists(Path.Combine(folder, text + ".pdf")))
		{
			text = name + "_" + num.ToString("D2");
			num++;
		}
		used.Add(text);
		return text;
	}
}
