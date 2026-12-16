using System;
using System.Collections.Generic;

namespace Pykhang.CadPdf;

public sealed class ExportReport
{
	public readonly List<string> Files = new List<string>();

	public readonly List<string> Errors = new List<string>();

	public int SheetsDone;

	public int FramesKept;

	public int FramesLost;

	public readonly List<string> FramesLostNames = new List<string>();

	public int TrimmedOut;

	public int OutsideViewports;

	public int Exploded;

	public int BlocksKept;

	public int ViewsNoCrop;

	public int ImgKept;

	public int ImgLost;

	public int XrefBound;

	public int XrefDead;

	public readonly List<string> XrefDeadNames = new List<string>();

	public long MsRevit;

	public long MsRead;

	public long MsFlatten;

	public long MsExplode;

	public long MsWrite;

	public long MsAcad;

	public long ElapsedMs;

	public string EngineUsed = "Nội bộ";

	public string Timing()
	{
		return "Revit xuất " + Sec(MsRevit) + " · đọc " + Sec(MsRead) + " · trải phẳng " + Sec(MsFlatten) + " · phá block " + Sec(MsExplode) + " · ghi " + Sec(MsWrite) + ((MsAcad > 0) ? (" · AutoCAD " + Sec(MsAcad)) : string.Empty);
	}

	private static string Sec(long ms)
	{
		return ((double)ms / 1000.0).ToString("F1") + "s";
	}

	public void Fail(string what, Exception ex)
	{
		Errors.Add(what + ": " + ((ex == null) ? "lỗi không rõ" : ex.Message));
	}
}
