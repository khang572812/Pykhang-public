using System;
using System.Collections.Generic;

namespace Pykhang.CadPdf;

public sealed class SheetPlan
{
	public ExportItem Item;

	public string DwgPath = string.Empty;

	public readonly HashSet<string> TitleBlockLayers = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

	public readonly HashSet<string> KeepBlockLayers = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

	public bool HasFrame;

	public double FrameMinX;

	public double FrameMinY;

	public double FrameMaxX;

	public double FrameMaxY;

	public bool HasSideFiles;
}
