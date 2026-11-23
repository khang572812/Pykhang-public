using System.Collections.Generic;
using System.IO;
using Autodesk.Revit.DB;

namespace Pykhang.CadPdf;

public sealed class VieExportOptions
{
	public string OutputFolder = string.Empty;

	public List<ExportItem> Items = new List<ExportItem>();

	public CadLayoutMode Mode = CadLayoutMode.ModelOneFile;

	public double GapMm = 500.0;

	public string MergedFileName = "PYKHANG_BanVe";

	public string SingleLayoutName = "Bản vẽ";

	public string Prefix = string.Empty;

	public string Suffix = string.Empty;

	public int ColumnsPerRow = 0;

	public bool TrueColor = true;

	public bool PropertiesByEntity = true;

	public bool MergeCoincidentLines = true;

	public bool TrimOutsideFrame = true;

	public bool ShowCropBorder = true;

	public bool ExplodeBlocks = true;

	public bool KeepBackgroundBlocks = false;

	public List<BuiltInCategory> KeepBlockCategories = new List<BuiltInCategory>
	{
		BuiltInCategory.OST_Walls,
		BuiltInCategory.OST_Floors,
		BuiltInCategory.OST_Ceilings,
		BuiltInCategory.OST_Roofs,
		BuiltInCategory.OST_Doors,
		BuiltInCategory.OST_Windows,
		BuiltInCategory.OST_Stairs,
		BuiltInCategory.OST_Columns,
		BuiltInCategory.OST_StructuralColumns,
		BuiltInCategory.OST_StructuralFraming,
		BuiltInCategory.OST_StructuralFoundation,
		BuiltInCategory.OST_Furniture,
		BuiltInCategory.OST_GenericModel
	};

	public bool WrapSheetInBlock = false;

	public string DwgVersion = "2013";

	public LinkColorMode CadLink = LinkColorMode.Keep;

	public int CadLinkRgb = 8421504;

	public LinkColorMode RevitLink = LinkColorMode.Keep;

	public int RevitLinkRgb = 8421504;

	public DwgEngine Engine = DwgEngine.NativeOnly;

	public bool AcadAudit = false;

	public bool PdfCombine = false;

	public string PdfCombinedName = "PYKHANG_BanVe";

	public int PdfInk = 0;

	public int PdfDpi = 1200;

	public int PdfRaster = 0;

	public string PdfPaper = string.Empty;

	public int PdfOrient = 0;

	public bool PdfHideCropBoundaries = true;

	public bool PdfHideScopeBoxes = true;

	public bool PdfHideRefPlanes = true;

	public bool PdfHideUnrefTags = true;

	public bool PdfMaskCoincidentLines = true;

	public string PdfPrefix = string.Empty;

	public string PdfSuffix = string.Empty;

	public string Validate()
	{
		if (Items == null || Items.Count == 0)
		{
			return "Chưa chọn bản vẽ nào.";
		}
		if (string.IsNullOrWhiteSpace(OutputFolder))
		{
			return "Chưa chọn thư mục xuất.";
		}
		if (!Directory.Exists(OutputFolder))
		{
			return "Thư mục xuất không tồn tại:\n" + OutputFolder;
		}
		if (double.IsNaN(GapMm) || double.IsInfinity(GapMm) || GapMm < 0.0)
		{
			return "Khe hở phải là số không âm.";
		}
		if (ColumnsPerRow < 0) return "Số bản vẽ mỗi hàng phải là số nguyên không âm.";
		if (DwgVersion != "2010" && DwgVersion != "2013" && DwgVersion != "2018")
			return "Bộ xử lý DWG hỗ trợ các phiên bản 2010, 2013 và 2018.";
		return null;
	}
}
