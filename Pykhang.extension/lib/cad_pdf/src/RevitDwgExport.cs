using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Autodesk.Revit.DB;

namespace Pykhang.CadPdf;

public static class RevitDwgExport
{
	public static List<SheetPlan> Run(Document doc, VieExportOptions opt, string tempDir, ExportReport report, Action<int, int, string> progress)
	{
		List<SheetPlan> list = new List<SheetPlan>();
		Directory.CreateDirectory(tempDir);
		DWGExportOptions dWGExportOptions = BuildOptions(doc, opt);
		HashSet<string> hashSet = ExportCollector.LayerNamesFor(doc, dWGExportOptions, new BuiltInCategory[1] { BuiltInCategory.OST_TitleBlocks });
		HashSet<string> hashSet2 = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
		if (opt.ExplodeBlocks && opt.KeepBackgroundBlocks)
		{
			foreach (string item in ExportCollector.LayerNamesFor(doc, dWGExportOptions, opt.KeepBlockCategories))
			{
				hashSet2.Add(item);
			}
			foreach (string item2 in ExportCollector.CadLinkLayerHints(doc))
			{
				hashSet2.Add(item2);
			}
		}
		List<ExportItem> list2 = opt.Items.OrderBy((ExportItem i) => i.Order).ToList();
		using (TransactionGroup transactionGroup = new TransactionGroup(doc, "PYKHANG – Xuất CAD"))
		{
			transactionGroup.Start();
			ApplyLinkOverrides(doc, opt, list2, report);
			if (opt.ShowCropBorder)
			{
				ShowCropRegions(doc, list2, report);
			}
			int num = 0;
			foreach (ExportItem item3 in list2)
			{
				num++;
				progress?.Invoke(num, list2.Count, item3.SafeFileName);
				SheetPlan sheetPlan = new SheetPlan
				{
					Item = item3
				};
				foreach (string item4 in hashSet)
				{
					sheetPlan.TitleBlockLayers.Add(item4);
				}
				foreach (string item5 in hashSet2)
				{
					sheetPlan.KeepBlockLayers.Add(item5);
				}
				try
				{
					if (item3.IsSheet)
					{
						ExportCollector.CollectFrame(doc, sheetPlan);
					}
					string text = "vie_" + num.ToString("D4");
					List<ElementId> views = new List<ElementId> { item3.Id };
					HashSet<string> before = SnapDwg(tempDir);
					bool flag = doc.Export(tempDir, text, views, dWGExportOptions);
					string text2 = FindProduced(tempDir, text);
					if (!flag || text2 == null)
					{
						report.Errors.Add(item3.SafeFileName + ": Revit không xuất được bản vẽ này.");
						continue;
					}
					sheetPlan.DwgPath = text2;
					sheetPlan.HasSideFiles = MadeSiblings(tempDir, before, text2);
					list.Add(sheetPlan);
					report.SheetsDone++;
				}
				catch (Exception ex)
				{
					report.Fail(item3.SafeFileName, ex);
				}
			}
			transactionGroup.RollBack();
		}
		return list;
	}

	private static void ShowCropRegions(Document doc, List<ExportItem> items, ExportReport report)
	{
		HashSet<long> hashSet = new HashSet<long>();
		List<View> list = new List<View>();
		foreach (ExportItem item in items)
		{
			foreach (View item2 in ExportCollector.ViewsOf(doc, item))
			{
				if (item2 != null && hashSet.Add(ExportCollector.IdOf(item2.Id)))
				{
					list.Add(item2);
				}
			}
		}
		if (list.Count == 0)
		{
			return;
		}
		using Transaction transaction = new Transaction(doc, "PYKHANG – Hiện nét bao view");
		transaction.Start();
		foreach (View item3 in list)
		{
			try
			{
				if (!item3.CropBoxActive)
				{
					report.ViewsNoCrop++;
				}
				else if (!item3.CropBoxVisible)
				{
					item3.CropBoxVisible = true;
				}
			}
			catch (Exception)
			{
				report.ViewsNoCrop++;
			}
		}
		transaction.Commit();
	}

	private static HashSet<string> SnapDwg(string dir)
	{
		HashSet<string> hashSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
		try
		{
			string[] files = Directory.GetFiles(dir);
			foreach (string item in files)
			{
				hashSet.Add(item);
			}
		}
		catch (Exception)
		{
		}
		return hashSet;
	}

	private static bool MadeSiblings(string dir, HashSet<string> before, string produced)
	{
		try
		{
			string[] files = Directory.GetFiles(dir);
			foreach (string text in files)
			{
				if (!before.Contains(text) && !string.Equals(text, produced, StringComparison.OrdinalIgnoreCase))
				{
					return true;
				}
			}
		}
		catch (Exception)
		{
		}
		return false;
	}

	private static string FindProduced(string dir, string baseName)
	{
		try
		{
			string text = Path.Combine(dir, baseName + ".dwg");
			if (File.Exists(text))
			{
				return text;
			}
			string[] files = Directory.GetFiles(dir, baseName + "*.dwg");
			if (files.Length != 0)
			{
				Array.Sort(files, (IComparer<string>)StringComparer.OrdinalIgnoreCase);
				return files[0];
			}
		}
		catch (Exception)
		{
		}
		return null;
	}

	public static DWGExportOptions BuildOptions(Document doc, VieExportOptions opt)
	{
		DWGExportOptions dWGExportOptions = new DWGExportOptions();
		dWGExportOptions.Colors = (opt.TrueColor ? ExportColorMode.TrueColorPerView : ExportColorMode.IndexColors);
		dWGExportOptions.PropOverrides = ((!opt.PropertiesByEntity) ? PropOverrideMode.ByLayer : PropOverrideMode.ByEntity);
		dWGExportOptions.LineScaling = LineScaling.PaperSpace;
		dWGExportOptions.PreserveCoincidentLines = !opt.MergeCoincidentLines;
		dWGExportOptions.TargetUnit = ExportUnit.Millimeter;
		dWGExportOptions.SharedCoords = false;
		dWGExportOptions.MergedViews = true;
		dWGExportOptions.HideScopeBox = true;
		dWGExportOptions.HideReferencePlane = true;
		dWGExportOptions.HideUnreferenceViewTags = true;
		dWGExportOptions.MarkNonplotLayers = false;
		dWGExportOptions.ExportOfSolids = SolidGeometry.Polymesh;
		dWGExportOptions.TextTreatment = TextTreatment.Exact;
		dWGExportOptions.FileVersion = ParseVersion(opt.DwgVersion);
		return dWGExportOptions;
	}

	private static ACADVersion ParseVersion(string s)
	{
		return (s ?? string.Empty).Trim() switch
		{
			"2007" => ACADVersion.R2007, 
			"2010" => ACADVersion.R2010, 
			"2018" => ACADVersion.Default, 
			_ => ACADVersion.R2013, 
		};
	}

	private static void ApplyLinkOverrides(Document doc, VieExportOptions opt, List<ExportItem> items, ExportReport report)
	{
		if (opt.CadLink == LinkColorMode.Keep && opt.RevitLink == LinkColorMode.Keep)
		{
			return;
		}
		List<ElementId> list = (from e in new FilteredElementCollector(doc).OfClass(typeof(ImportInstance))
			select e.Id).ToList();
		List<ElementId> list2 = (from e in new FilteredElementCollector(doc).OfClass(typeof(RevitLinkInstance))
			select e.Id).ToList();
		if (list.Count == 0 && list2.Count == 0)
		{
			return;
		}
		List<View> list3 = new List<View>();
		foreach (ExportItem item in items)
		{
			list3.AddRange(ExportCollector.ViewsOf(doc, item));
		}
		using Transaction transaction = new Transaction(doc, "PYKHANG – Màu link trước khi xuất");
		transaction.Start();
		foreach (View item2 in list3)
		{
			Paint(item2, list, opt.CadLink, opt.CadLinkRgb);
			Paint(item2, list2, opt.RevitLink, opt.RevitLinkRgb);
		}
		transaction.Commit();
	}

	private static void Paint(View v, List<ElementId> ids, LinkColorMode mode, int rgb)
	{
		if (mode == LinkColorMode.Keep || ids.Count == 0)
		{
			return;
		}
		if (mode == LinkColorMode.Hide)
		{
			foreach (ElementId id in ids)
			{
				try
				{
					v.HideElements(new List<ElementId> { id });
				}
				catch (Exception)
				{
				}
			}
			return;
		}
		Color color = new Color((byte)((rgb >> 16) & 0xFF), (byte)((rgb >> 8) & 0xFF), (byte)(rgb & 0xFF));
		OverrideGraphicSettings overrideGraphicSettings = new OverrideGraphicSettings();
		overrideGraphicSettings.SetProjectionLineColor(color);
		overrideGraphicSettings.SetCutLineColor(color);
		try
		{
			overrideGraphicSettings.SetSurfaceForegroundPatternColor(color);
			overrideGraphicSettings.SetCutForegroundPatternColor(color);
		}
		catch (Exception)
		{
		}
		if (mode == LinkColorMode.Halftone)
		{
			overrideGraphicSettings.SetHalftone(halftone: true);
		}
		foreach (ElementId id2 in ids)
		{
			try
			{
				v.SetElementOverrides(id2, overrideGraphicSettings);
			}
			catch (Exception)
			{
			}
		}
	}
}
