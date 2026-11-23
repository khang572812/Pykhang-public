using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using Autodesk.Revit.DB;

namespace Pykhang.CadPdf;

public static class ExportCollector
{
	public sealed class SheetSetInfo
	{
		public string Name = string.Empty;

		public readonly HashSet<long> Ids = new HashSet<long>();

		public override string ToString()
		{
			return Name;
		}
	}

	public sealed class NaturalOrder : IComparer<string>
	{
		public int Compare(string a, string b)
		{
			a = a ?? string.Empty;
			b = b ?? string.Empty;
			int i = 0;
			int j = 0;
			while (i < a.Length && j < b.Length)
			{
				if (char.IsDigit(a[i]) && char.IsDigit(b[j]))
				{
					int num = i;
					int num2 = j;
					for (; i < a.Length && char.IsDigit(a[i]); i++)
					{
					}
					for (; j < b.Length && char.IsDigit(b[j]); j++)
					{
					}
					string text = a.Substring(num, i - num).TrimStart('0');
					string text2 = b.Substring(num2, j - num2).TrimStart('0');
					if (text.Length != text2.Length)
					{
						return text.Length - text2.Length;
					}
					int num3 = string.CompareOrdinal(text, text2);
					if (num3 != 0)
					{
						return num3;
					}
				}
				else
				{
					int num4 = char.ToUpperInvariant(a[i]).CompareTo(char.ToUpperInvariant(b[j]));
					if (num4 != 0)
					{
						return num4;
					}
					i++;
					j++;
				}
			}
			return a.Length - i - (b.Length - j);
		}
	}

	private const double FtToMm = 304.8;

	public static List<ExportItem> ListSheets(Document doc)
	{
		return (from ViewSheet s in new FilteredElementCollector(doc).OfClass(typeof(ViewSheet))
			where !s.IsPlaceholder
			select s).OrderBy((ViewSheet s) => s.SheetNumber, new NaturalOrder()).Select((ViewSheet s, int i) => new ExportItem
		{
			Id = s.Id,
			Number = (s.SheetNumber ?? string.Empty),
			Name = (s.Name ?? string.Empty),
			IsSheet = true,
			ScaleText = string.Empty,
			Order = i
		}).ToList();
	}

	public static List<SheetSetInfo> ListSheetSets(Document doc)
	{
		List<SheetSetInfo> list = new List<SheetSetInfo>();
		try
		{
			IOrderedEnumerable<ViewSheetSet> orderedEnumerable = new FilteredElementCollector(doc).OfClass(typeof(ViewSheetSet)).Cast<ViewSheetSet>().OrderBy((ViewSheetSet s) => s.Name, new NaturalOrder());
			foreach (ViewSheetSet item in orderedEnumerable)
			{
				SheetSetInfo sheetSetInfo = new SheetSetInfo
				{
					Name = (item.Name ?? string.Empty)
				};
				try
				{
					foreach (View view in item.Views)
					{
						if (view != null)
						{
							sheetSetInfo.Ids.Add(IdOf(view.Id));
						}
					}
				}
				catch (Exception)
				{
				}
				if (sheetSetInfo.Ids.Count > 0)
				{
					list.Add(sheetSetInfo);
				}
			}
		}
		catch (Exception)
		{
		}
		return list;
	}

	public static long IdOf(ElementId id)
	{
		if (id == null)
		{
			return -1;
		}
		return id.Value;
	}

	public static ExportItem CurrentItem(Document doc, View v)
	{
		if (v == null)
		{
			return null;
		}
		try
		{
			if (v.IsTemplate)
			{
				return null;
			}
			if (v is ViewSheet viewSheet)
			{
				if (viewSheet.IsPlaceholder)
				{
					return null;
				}
				return new ExportItem
				{
					Id = viewSheet.Id,
					Number = (viewSheet.SheetNumber ?? string.Empty),
					Name = (viewSheet.Name ?? string.Empty),
					IsSheet = true,
					Order = 0
				};
			}
			if (!v.CanBePrinted)
			{
				return null;
			}
			if (v.ViewType == ViewType.Schedule || v.ViewType == ViewType.ProjectBrowser || v.ViewType == ViewType.SystemBrowser || v.ViewType == ViewType.Legend)
			{
				return null;
			}
			return new ExportItem
			{
				Id = v.Id,
				Number = string.Empty,
				Name = (v.Name ?? string.Empty),
				IsSheet = false,
				ScaleText = ((v.Scale > 0) ? ("1:" + v.Scale) : string.Empty),
				Order = 0
			};
		}
		catch (Exception)
		{
			return null;
		}
	}

	public static List<ExportItem> ListViews(Document doc)
	{
		HashSet<ViewType> ok = new HashSet<ViewType>
		{
			ViewType.FloorPlan,
			ViewType.CeilingPlan,
			ViewType.EngineeringPlan,
			ViewType.AreaPlan,
			ViewType.Section,
			ViewType.Elevation,
			ViewType.Detail,
			ViewType.ThreeD,
			ViewType.DraftingView
		};
		return (from View v in new FilteredElementCollector(doc).OfClass(typeof(View))
			where !v.IsTemplate && v.CanBePrinted && ok.Contains(v.ViewType)
			select v).OrderBy((View v) => v.Name, new NaturalOrder()).Select((View v, int i) => new ExportItem
		{
			Id = v.Id,
			Number = string.Empty,
			Name = (v.Name ?? string.Empty),
			IsSheet = false,
			ScaleText = ((v.Scale > 0) ? ("1:" + v.Scale) : string.Empty),
			Order = i
		}).ToList();
	}

	public static List<View> ViewsOf(Document doc, ExportItem item)
	{
		List<View> list = new List<View>();
		if (item == null)
		{
			return list;
		}
		try
		{
			if (doc.GetElement(item.Id) is ViewSheet viewSheet)
			{
				foreach (ElementId allViewport in viewSheet.GetAllViewports())
				{
					if (doc.GetElement(allViewport) is Viewport viewport && doc.GetElement(viewport.ViewId) is View item2)
					{
						list.Add(item2);
					}
				}
				return list;
			}
			if (doc.GetElement(item.Id) is View item3)
			{
				list.Add(item3);
			}
		}
		catch (Exception)
		{
		}
		return list;
	}

	public static void CollectFrame(Document doc, SheetPlan plan)
	{
		if (!(doc.GetElement(plan.Item.Id) is ViewSheet viewSheet))
		{
			return;
		}
		double num = double.MaxValue;
		double num2 = double.MaxValue;
		double num3 = double.MinValue;
		double num4 = double.MinValue;
		bool flag = false;
		try
		{
			IList<Element> list = new FilteredElementCollector(doc, viewSheet.Id).OfCategory(BuiltInCategory.OST_TitleBlocks).WhereElementIsNotElementType().ToElements();
			foreach (Element item in list)
			{
				BoundingBoxXYZ boundingBoxXYZ;
				try
				{
					boundingBoxXYZ = item.get_BoundingBox((View)viewSheet);
				}
				catch (Exception)
				{
					continue;
				}
				if (boundingBoxXYZ == null)
				{
					continue;
				}
				foreach (XYZ item2 in Corners(boundingBoxXYZ))
				{
					double num5 = item2.X * 304.8;
					double num6 = item2.Y * 304.8;
					if (num5 < num)
					{
						num = num5;
					}
					if (num6 < num2)
					{
						num2 = num6;
					}
					if (num5 > num3)
					{
						num3 = num5;
					}
					if (num6 > num4)
					{
						num4 = num6;
					}
					flag = true;
				}
			}
		}
		catch (Exception)
		{
		}
		if (flag && !(num3 - num < 1.0) && !(num4 - num2 < 1.0))
		{
			plan.HasFrame = true;
			plan.FrameMinX = num;
			plan.FrameMinY = num2;
			plan.FrameMaxX = num3;
			plan.FrameMaxY = num4;
		}
	}

	private static IEnumerable<XYZ> Corners(BoundingBoxXYZ bb)
	{
		Transform t = bb.Transform ?? Transform.Identity;
		XYZ mn = bb.Min;
		XYZ mx = bb.Max;
		for (int i = 0; i < 8; i++)
		{
			XYZ p = new XYZ(((i & 1) == 0) ? mn.X : mx.X, ((i & 2) == 0) ? mn.Y : mx.Y, ((i & 4) == 0) ? mn.Z : mx.Z);
			yield return t.OfPoint(p);
		}
	}

	public static string Clean(string s)
	{
		if (string.IsNullOrWhiteSpace(s))
		{
			return string.Empty;
		}
		StringBuilder stringBuilder = new StringBuilder(s.Length);
		foreach (char c in s)
		{
			if (c < ' ')
			{
				stringBuilder.Append('_');
			}
			else
			{
				stringBuilder.Append(("<>/\\\":;?*|,=`".IndexOf(c) >= 0) ? '_' : c);
			}
		}
		string text = stringBuilder.ToString().Trim();
		if (text.Length > 200)
		{
			text = text.Substring(0, 200);
		}
		return text;
	}

	public static HashSet<string> LayerNamesFor(Document doc, DWGExportOptions dwgOpt, IEnumerable<BuiltInCategory> cats)
	{
		HashSet<string> hashSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
		ExportLayerTable exportLayerTable = null;
		try
		{
			exportLayerTable = dwgOpt.GetExportLayerTable();
		}
		catch (Exception)
		{
		}
		foreach (BuiltInCategory cat in cats)
		{
			Category category = null;
			try
			{
				category = Category.GetCategory(doc, cat);
			}
			catch (Exception)
			{
			}
			if (category == null)
			{
				continue;
			}
			if (exportLayerTable != null)
			{
				try
				{
					foreach (ExportLayerKey key in exportLayerTable.GetKeys())
					{
						if (!string.Equals(key.CategoryName, category.Name, StringComparison.OrdinalIgnoreCase))
						{
							continue;
						}
						ExportLayerInfo exportLayerInfo = exportLayerTable[key];
						if (exportLayerInfo != null)
						{
							if (!string.IsNullOrEmpty(exportLayerInfo.LayerName))
							{
								hashSet.Add(exportLayerInfo.LayerName);
							}
							if (!string.IsNullOrEmpty(exportLayerInfo.CutLayerName))
							{
								hashSet.Add(exportLayerInfo.CutLayerName);
							}
						}
					}
				}
				catch (Exception)
				{
				}
			}
			hashSet.Add(category.Name);
		}
		return hashSet;
	}

	public static HashSet<string> CadLinkLayerHints(Document doc)
	{
		HashSet<string> hashSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
		try
		{
			foreach (Element item in new FilteredElementCollector(doc).OfClass(typeof(ImportInstance)))
			{
				string text = null;
				try
				{
					Element element = doc.GetElement(item.GetTypeId());
					if (element != null)
					{
						text = element.Name;
					}
				}
				catch (Exception)
				{
				}
				if (!string.IsNullOrWhiteSpace(text))
				{
					string text2 = text.Trim();
					int num = text2.LastIndexOf('.');
					if (num > 0)
					{
						text2 = text2.Substring(0, num);
					}
					if (text2.Length >= 3)
					{
						hashSet.Add(text2);
					}
				}
			}
		}
		catch (Exception)
		{
		}
		return hashSet;
	}
}
