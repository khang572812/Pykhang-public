using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using ACadSharp;
using ACadSharp.Entities;
using ACadSharp.IO;
using ACadSharp.Objects;
using ACadSharp.Tables;
using CSMath;

namespace Pykhang.CadPdf;

internal static class DwgMerge
{
	private sealed class Port
	{
		public double MX0;

		public double MY0;

		public double MX1;

		public double MY1;

		public double S;

		public double TX;

		public double TY;

		public double PX0;

		public double PY0;

		public double PX1;

		public double PY1;

		public Layer Lay;

		public XYZ Target;

		public double Twist;

		// Model -> paper, checked against AutoCAD 2025 (trans WCS->DCS->PSDCS):
		// paper = Center + S * (Rz(Twist) * (P - ViewTarget) - ViewCenter); ViewCenter is in DCS.
		public void Apply(Entity e)
		{
			if (Target.X != 0.0 || Target.Y != 0.0) CadGeometry.Translate(e, new XYZ(-Target.X, -Target.Y, 0.0));
			if (Math.Abs(Twist) > 1E-12) CadGeometry.Transform(e, CSMath.Transform.CreateRotation(XYZ.AxisZ, Twist));
			CadGeometry.Scale(e, new XYZ(S, S, S));
			CadGeometry.Translate(e, new XYZ(TX, TY, 0.0));
		}

		public static Port From(Viewport vp)
		{
			double viewHeight = vp.ViewHeight;
			if (!(viewHeight > 1E-09) || !(vp.Height > 1E-09) || !(vp.Width > 1E-09))
			{
				return null;
			}
			double num = vp.Height / viewHeight;
			double num2 = viewHeight * 0.5;
			double num3 = vp.Width / num * 0.5;
			double twist = vp.TwistAngle;
			double cos = Math.Cos(twist);
			double sin = Math.Sin(twist);
			XYZ target = vp.ViewTarget;
			// Model-space centre of the window: Target + Rz(-Twist) * ViewCenter.
			double x = target.X + cos * vp.ViewCenter.X + sin * vp.ViewCenter.Y;
			double y = target.Y - sin * vp.ViewCenter.X + cos * vp.ViewCenter.Y;
			// A twisted window is a rotated rectangle; use its axis-aligned bounds.
			double hw = Math.Abs(cos) * num3 + Math.Abs(sin) * num2;
			double hh = Math.Abs(sin) * num3 + Math.Abs(cos) * num2;
			num3 = hw;
			num2 = hh;
			double num4 = num3 * 0.01;
			double num5 = num2 * 0.01;
			return new Port
			{
				MX0 = x - num3 - num4,
				MY0 = y - num2 - num5,
				MX1 = x + num3 + num4,
				MY1 = y + num2 + num5,
				S = num,
				Target = target,
				Twist = twist,
				TX = vp.Center.X - vp.ViewCenter.X * num,
				TY = vp.Center.Y - vp.ViewCenter.Y * num,
				PX0 = vp.Center.X - vp.Width * 0.5,
				PY0 = vp.Center.Y - vp.Height * 0.5,
				PX1 = vp.Center.X + vp.Width * 0.5,
				PY1 = vp.Center.Y + vp.Height * 0.5,
				Lay = vp.Layer
			};
		}

		public double Ratio(double[] b)
		{
			if (b == null)
			{
				return 0.0;
			}
			double num = Math.Min(b[2], MX1) - Math.Max(b[0], MX0);
			double num2 = Math.Min(b[3], MY1) - Math.Max(b[1], MY0);
			if (num <= 0.0 || num2 <= 0.0)
			{
				return 0.0;
			}
			double num3 = b[2] - b[0];
			double num4 = b[3] - b[1];
			double num5 = num3 * num4;
			if (num5 <= 1E-09)
			{
				return 1.0;
			}
			return num * num2 / num5;
		}
	}

	public static List<string> Run(List<SheetPlan> plans, ExportOptions opt, ExportReport report, Action<int, int, string> progress)
	{
		List<string> list = new List<string>();
		if (plans == null || plans.Count == 0)
		{
			return list;
		}
		DwgXref.Clear();
		try
		{
			if (opt.Mode == CadLayoutMode.SeparateFiles)
			{
				return Separate(plans, opt, report, progress);
			}
			return Merged(plans, opt, report, progress, list);
		}
		finally
		{
			DwgXref.Clear();
		}
	}

	private static List<string> Separate(List<SheetPlan> plans, ExportOptions opt, ExportReport report, Action<int, int, string> progress)
	{
		List<string> list = new List<string>();
		HashSet<string> used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
		for (int i = 0; i < plans.Count; i++)
		{
			SheetPlan sheetPlan = plans[i];
			progress?.Invoke(i + 1, plans.Count, sheetPlan.Item.SafeFileName);
			try
			{
				string s = opt.Prefix + sheetPlan.Item.SafeFileName + opt.Suffix;
				string text = FreePath(opt.OutputFolder, ExportItem.Sanitize(s), used);
				if (!opt.ExplodeBlocks && !sheetPlan.HasSideFiles)
				{
					Stopwatch stopwatch = Stopwatch.StartNew();
					File.Copy(sheetPlan.DwgPath, text, overwrite: false);
					report.MsWrite += stopwatch.ElapsedMilliseconds;
					list.Add(text);
					if (sheetPlan.Item.IsSheet && sheetPlan.HasFrame)
					{
						report.FramesKept++;
					}
					continue;
				}
				Stopwatch stopwatch2 = Stopwatch.StartNew();
				CadDocument cadDocument = Read(sheetPlan.DwgPath, opt, report);
				report.MsRead += stopwatch2.ElapsedMilliseconds;
				if (cadDocument == null)
				{
					report.Errors.Add(sheetPlan.Item.SafeFileName + ": không đọc được DWG tạm.");
					continue;
				}
				stopwatch2.Restart();
				report.Exploded += DwgExplode.Run(cadDocument.ModelSpace, sheetPlan, opt, report, frameAware: false);
				foreach (BlockRecord item in PaperSpaces(cadDocument))
				{
					report.Exploded += DwgExplode.Run(item, sheetPlan, opt, report, frameAware: true);
				}
				report.MsExplode += stopwatch2.ElapsedMilliseconds;
				cadDocument.Header.Version = Version(opt.DwgVersion);
				stopwatch2.Restart();
				Write(text, cadDocument);
				report.MsWrite += stopwatch2.ElapsedMilliseconds;
				list.Add(text);
				if (sheetPlan.Item.IsSheet && sheetPlan.HasFrame)
				{
					report.FramesKept++;
				}
			}
			catch (Exception ex)
			{
				report.Fail(sheetPlan.Item.SafeFileName, ex);
			}
		}
		return list;
	}

	private static List<BlockRecord> PaperSpaces(CadDocument doc)
	{
		List<BlockRecord> list = new List<BlockRecord>();
		try
		{
			foreach (BlockRecord blockRecord in doc.BlockRecords)
			{
				string text = blockRecord.Name ?? string.Empty;
				if (text.StartsWith("*Paper_Space", StringComparison.OrdinalIgnoreCase))
				{
					list.Add(blockRecord);
				}
			}
		}
		catch (Exception)
		{
		}
		return list;
	}

	private static List<string> Merged(List<SheetPlan> plans, ExportOptions opt, ExportReport report, Action<int, int, string> progress, List<string> written)
	{
		CadDocument cadDocument = new CadDocument(Version(opt.DwgVersion));
		cadDocument.UpdateCollections(createDictionaries: true, createDefaults: true);
		double num = 0.0;
		double num2 = 0.0;
		double num3 = 0.0;
		double rightEdge = 0.0;
		double bottomEdge = 0.0;
		int num4 = 0;
		int num5 = ((opt.ColumnsPerRow > 0) ? opt.ColumnsPerRow : int.MaxValue);
		ACadSharp.Objects.Layout layout = null;
		if (opt.Mode == CadLayoutMode.LayoutOneFile)
		{
			layout = MakeLayout(cadDocument, string.IsNullOrWhiteSpace(opt.SingleLayoutName) ? "Bản vẽ" : opt.SingleLayoutName.Trim(), 1);
		}
		HashSet<string> used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
		for (int i = 0; i < plans.Count; i++)
		{
			SheetPlan sheetPlan = plans[i];
			progress?.Invoke(i + 1, plans.Count, sheetPlan.Item.SafeFileName);
			CadDocument cadDocument2 = null;
			Stopwatch stopwatch = Stopwatch.StartNew();
			try
			{
				cadDocument2 = Read(sheetPlan.DwgPath, opt, report);
			}
			catch (Exception ex)
			{
				report.Fail(sheetPlan.Item.SafeFileName, ex);
			}
			report.MsRead += stopwatch.ElapsedMilliseconds;
			if (cadDocument2 == null)
			{
				report.Errors.Add(sheetPlan.Item.SafeFileName + ": không đọc được DWG tạm.");
				continue;
			}
			try
			{
				stopwatch.Restart();
				string name = UniqueName("PYKHANG_" + sheetPlan.Item.SafeFileName, used, cadDocument);
				BlockRecord blockRecord = new BlockRecord(name)
				{
					IsExplodable = true
				};
				Pull(cadDocument2, blockRecord, sheetPlan, opt, report);
				report.MsFlatten += stopwatch.ElapsedMilliseconds;
				Insert insert = new Insert(blockRecord);
				stopwatch.Restart();
				report.Exploded += DwgExplode.Run(blockRecord, sheetPlan, opt, report, frameAware: true);
				report.MsExplode += stopwatch.ElapsedMilliseconds;
				PlaceBox(blockRecord, sheetPlan, out var x, out var y, out var x2, out var y2);
				double num6 = x2 - x;
				double num7 = y2 - y;
				if (!(num6 > 0.0) || double.IsNaN(num6))
				{
					num6 = 0.0;
				}
				if (!(num7 > 0.0) || double.IsNaN(num7))
				{
					num7 = 0.0;
				}
				if (opt.Mode == CadLayoutMode.LayoutPerSheet)
				{
					ACadSharp.Objects.Layout layout2 = MakeLayout(cadDocument, (i + 1).ToString(), i + 1);
					SetPaper(layout2, num6, num7);
					Land(cadDocument, blockRecord, insert, layout2.AssociatedBlock, 0.0 - x, 0.0 - y, opt);
					continue;
				}
				if (num4 >= num5)
				{
					num4 = 0;
					num = 0.0;
					num2 -= num3 + opt.GapMm;
					num3 = 0.0;
				}
				BlockRecord space = ((opt.Mode == CadLayoutMode.LayoutOneFile && layout != null) ? layout.AssociatedBlock : cadDocument.ModelSpace);
				// Align each row at its top; mixed sheet heights must not overlap.
				Land(cadDocument, blockRecord, insert, space, num - x, num2 - y2, opt);
				rightEdge = Math.Max(rightEdge, num + num6);
				bottomEdge = Math.Min(bottomEdge, num2 - num7);
				num += num6 + opt.GapMm;
				if (num7 > num3)
				{
					num3 = num7;
				}
				num4++;
			}
			catch (Exception ex2)
			{
				report.Fail(sheetPlan.Item.SafeFileName, ex2);
			}
		}
		if (opt.Mode == CadLayoutMode.LayoutOneFile && layout != null)
		{
			// Paper coordinates must contain every row, including the negative Y rows.
			foreach (Entity entity in layout.AssociatedBlock.Entities)
			{
				if (!(entity is Viewport)) CadGeometry.Translate(entity, new XYZ(0, -bottomEdge, 0));
			}
			SetPaper(layout, Math.Max(rightEdge, 1.0), Math.Max(-bottomEdge, 1.0));
		}
		if (opt.Mode != CadLayoutMode.ModelOneFile)
		{
			DropDefaultLayout(cadDocument);
		}
		string name2 = ExportItem.Sanitize(opt.Prefix + (string.IsNullOrWhiteSpace(opt.MergedFileName) ? "PYKHANG_BanVe" : opt.MergedFileName.Trim()) + opt.Suffix);
		string text = FreePath(opt.OutputFolder, name2, new HashSet<string>(StringComparer.OrdinalIgnoreCase));
		Stopwatch stopwatch2 = Stopwatch.StartNew();
		try
		{
			Write(text, cadDocument);
			written.Add(text);
		}
		catch (Exception ex3)
		{
			report.Fail("Ghi file gộp", ex3);
		}
		report.MsWrite += stopwatch2.ElapsedMilliseconds;
		return written;
	}

	private static bool Flatten(CadDocument src, BlockRecord dst, ExportReport report)
	{
		BlockRecord blockRecord = null;
		int num = 0;
		try
		{
			foreach (BlockRecord blockRecord2 in src.BlockRecords)
			{
				string text = blockRecord2.Name ?? string.Empty;
				if (text.StartsWith("*Paper_Space", StringComparison.OrdinalIgnoreCase))
				{
					int count = blockRecord2.Entities.Count;
					if (count > num)
					{
						num = count;
						blockRecord = blockRecord2;
					}
				}
			}
		}
		catch (Exception)
		{
		}
		if (blockRecord == null || num <= 1)
		{
			return false;
		}
		List<Viewport> list = new List<Viewport>();
		foreach (Entity entity in blockRecord.Entities)
		{
			if (entity is Viewport item)
			{
				list.Add(item);
			}
		}
		List<Viewport> list2 = new List<Viewport>();
		foreach (Viewport item2 in list)
		{
			if (!IsDummyPort(item2))
			{
				list2.Add(item2);
			}
		}
		if (list2.Count == 0)
		{
			foreach (Viewport item3 in list)
			{
				if (item3.ViewHeight > 1E-09 && item3.Height > 1E-09 && item3.Width > 1E-09)
				{
					list2.Add(item3);
				}
			}
		}
		bool flag = false;
		try
		{
			flag = src.ModelSpace.Entities.Count > 0;
		}
		catch (Exception)
		{
		}
		List<Entity> list3 = new List<Entity>();
		foreach (Entity entity2 in blockRecord.Entities)
		{
			if (!(entity2 is Viewport))
			{
				try
				{
					list3.Add((Entity)entity2.Clone());
				}
				catch (Exception)
				{
				}
			}
		}
		List<Entity> list4 = new List<Entity>();
		List<double[]> list5 = new List<double[]>();
		foreach (Entity entity3 in src.ModelSpace.Entities)
		{
			list4.Add(entity3);
			list5.Add(MakeBox(entity3));
		}
		List<Port> list6 = new List<Port>();
		foreach (Viewport item4 in list2)
		{
			Port port = Port.From(item4);
			if (port != null)
			{
				list6.Add(port);
			}
		}
		int dropped = 0;
		bool flag2 = PourAll(list4, list5, list3, list6, ref dropped);
		report.OutsideViewports += dropped;
		if (flag && !flag2)
		{
			return false;
		}
		if (list3.Count == 0)
		{
			return false;
		}
		foreach (Entity item5 in list3)
		{
			try
			{
				dst.Entities.Add(item5);
			}
			catch (Exception)
			{
			}
		}
		return true;
	}

	private static int TrimToFrame(BlockRecord dst, SheetPlan p, ExportOptions opt)
	{
		if (opt == null || !opt.TrimOutsideFrame)
		{
			return 0;
		}
		if (p == null || !p.HasFrame)
		{
			return 0;
		}
		double num = p.FrameMinX - 2.0;
		double num2 = p.FrameMinY - 2.0;
		double num3 = p.FrameMaxX + 2.0;
		double num4 = p.FrameMaxY + 2.0;
		if (num3 - num < 10.0 || num4 - num2 < 10.0)
		{
			return 0;
		}
		List<Entity> list = new List<Entity>();
		foreach (Entity entity in dst.Entities)
		{
			if (entity is Line { StartPoint: { X: var x }, StartPoint: { Y: var y }, EndPoint: { X: var x2 }, EndPoint: { Y: var y2 } } line)
			{
				if (!ClipSegment(ref x, ref y, ref x2, ref y2, num, num2, num3, num4))
				{
					list.Add(entity);
					continue;
				}
				try
				{
					line.StartPoint = new XYZ(x, y, line.StartPoint.Z);
					line.EndPoint = new XYZ(x2, y2, line.EndPoint.Z);
				}
				catch (Exception)
				{
				}
			}
			else
			{
				double[] array = MakeBox(entity);
				if (array != null && (array[2] < num || array[0] > num3 || array[3] < num2 || array[1] > num4))
				{
					list.Add(entity);
				}
			}
		}
		foreach (Entity item in list)
		{
			try
			{
				dst.Entities.Remove(item);
			}
			catch (Exception)
			{
			}
		}
		return list.Count;
	}

	private static bool IsDummyPort(Viewport v)
	{
		if (!(v.ViewHeight > 1E-09) || !(v.Height > 1E-09) || !(v.Width > 1E-09))
		{
			return true;
		}
		double num = v.Height / v.ViewHeight;
		if (Math.Abs(num - 1.0) > 1E-06)
		{
			return false;
		}
		return Math.Abs(v.Center.X - v.ViewCenter.X) < 1E-06 && Math.Abs(v.Center.Y - v.ViewCenter.Y) < 1E-06;
	}

	private static bool PourAll(List<Entity> model, List<double[]> mbox, List<Entity> basket, List<Port> ports, ref int dropped)
	{
		if (ports.Count == 0)
		{
			return false;
		}
		int num = 0;
		for (int i = 0; i < model.Count; i++)
		{
			Entity entity = model[i];
			if (entity is Line line)
			{
				foreach (Port port2 in ports)
				{
					double x = line.StartPoint.X;
					double y = line.StartPoint.Y;
					double x2 = line.EndPoint.X;
					double y2 = line.EndPoint.Y;
					if (!ClipSegment(ref x, ref y, ref x2, ref y2, port2.MX0, port2.MY0, port2.MX1, port2.MY1))
					{
						continue;
					}
					try
					{
						Line line2 = (Line)line.Clone();
						line2.StartPoint = new XYZ(x, y, line.StartPoint.Z);
						line2.EndPoint = new XYZ(x2, y2, line.EndPoint.Z);
						if (Place(line2, port2, basket))
						{
							num++;
						}
					}
					catch (Exception)
					{
					}
				}
				continue;
			}
			double[] b = mbox[i];
			Port port = null;
			double num2 = 0.0;
			bool flag = false;
			foreach (Port port3 in ports)
			{
				double num3 = port3.Ratio(b);
				if (num3 > num2)
				{
					num2 = num3;
					port = port3;
				}
				if (num3 < 0.5)
				{
					continue;
				}
				try
				{
					if (Place((Entity)entity.Clone(), port3, basket))
					{
						num++;
						flag = true;
					}
				}
				catch (Exception)
				{
				}
			}
			if (flag)
			{
				continue;
			}
			if (port == null && b != null)
			{
				// Located but outside every viewport window: AutoCAD would clip it away too.
				// Dumping it into the first viewport put stray lines on the sheet.
				dropped++;
				continue;
			}
			Port p = port ?? ports[0];
			try
			{
				if (Place((Entity)entity.Clone(), p, basket))
				{
					num++;
				}
			}
			catch (Exception)
			{
			}
		}
		return num > 0;
	}

	private static bool Place(Entity e, Port p, List<Entity> basket)
	{
		try
		{
			p.Apply(e);
			basket.Add(e);
			return true;
		}
		catch (Exception)
		{
			return false;
		}
	}

	private static bool ClipSegment(ref double x0, ref double y0, ref double x1, ref double y1, double rx0, double ry0, double rx1, double ry1)
	{
		double num = x1 - x0;
		double num2 = y1 - y0;
		double num3 = 0.0;
		double num4 = 1.0;
		double[] array = new double[4]
		{
			0.0 - num,
			num,
			0.0 - num2,
			num2
		};
		double[] array2 = new double[4]
		{
			x0 - rx0,
			rx1 - x0,
			y0 - ry0,
			ry1 - y0
		};
		for (int i = 0; i < 4; i++)
		{
			if (Math.Abs(array[i]) < 1E-12)
			{
				if (array2[i] < 0.0)
				{
					return false;
				}
				continue;
			}
			double num5 = array2[i] / array[i];
			if (array[i] < 0.0)
			{
				if (num5 > num4)
				{
					return false;
				}
				if (num5 > num3)
				{
					num3 = num5;
				}
			}
			else
			{
				if (num5 < num3)
				{
					return false;
				}
				if (num5 < num4)
				{
					num4 = num5;
				}
			}
		}
		double num6 = x0 + num3 * num;
		double num7 = y0 + num3 * num2;
		double num8 = x0 + num4 * num;
		double num9 = y0 + num4 * num2;
		x0 = num6;
		y0 = num7;
		x1 = num8;
		y1 = num9;
		return true;
	}

	private static void Land(CadDocument doc, BlockRecord br, Insert insert, BlockRecord space, double dx, double dy, ExportOptions opt)
	{
		if (opt.WrapSheetInBlock)
		{
			doc.BlockRecords.Add(br);
			insert.InsertPoint = new XYZ(dx, dy, 0.0);
			space.Entities.Add(insert);
			return;
		}
		XYZ translation = new XYZ(dx, dy, 0.0);
		List<Entity> list = new List<Entity>(br.Entities);
		foreach (Entity item in list)
		{
			try
			{
				CadGeometry.Translate(item, translation);
			}
			catch (Exception)
			{
			}
			try
			{
				br.Entities.Remove(item);
				space.Entities.Add(item);
			}
			catch (Exception)
			{
			}
		}
	}

	private static void Pull(CadDocument src, BlockRecord dst, SheetPlan p, ExportOptions opt, ExportReport report)
	{
		if (p.Item != null && p.Item.IsSheet)
		{
			if (Flatten(src, dst, report))
			{
				report.FramesKept++;
				report.TrimmedOut += TrimToFrame(dst, p, opt);
				return;
			}
			report.FramesLost++;
			if (report.FramesLostNames.Count < 8)
			{
				report.FramesLostNames.Add(p.Item.SafeFileName);
			}
		}
		foreach (Entity entity in src.ModelSpace.Entities)
		{
			try
			{
				dst.Entities.Add((Entity)entity.Clone());
			}
			catch (Exception)
			{
			}
		}
	}

	private static CadDocument Read(string path, ExportOptions opt, ExportReport report)
	{
		if (string.IsNullOrEmpty(path) || !File.Exists(path))
		{
			return null;
		}
		CadDocument cadDocument;
		using (DwgReader dwgReader = new DwgReader(path))
		{
			cadDocument = dwgReader.Read();
		}
		if (cadDocument == null)
		{
			return null;
		}
		cadDocument.UpdateCollections(createDictionaries: true, createDefaults: true);
		string text = null;
		try
		{
			text = Path.GetDirectoryName(path);
		}
		catch (Exception)
		{
		}
		try
		{
			DwgImage.Rebase(cadDocument, text, opt, report);
		}
		catch (Exception ex2)
		{
			report.Fail("Cứu ảnh trong bản vẽ", ex2);
		}
		try
		{
			DwgXref.Resolve(cadDocument, text, report);
		}
		catch (Exception ex3)
		{
			report.Fail("Hoá giải link CAD (xref)", ex3);
		}
		return cadDocument;
	}

	private static void Write(string path, CadDocument doc)
	{
		try
		{
			doc.RestoreHandles();
		}
		catch (Exception)
		{
		}
		using DwgWriter dwgWriter = new DwgWriter(path, doc);
		dwgWriter.Write();
	}

	private static ACadVersion Version(string s)
	{
		switch ((s ?? string.Empty).Trim())
		{
		case "2010":
			return ACadVersion.AC1024;
		case "2018":
			return ACadVersion.AC1032;
		default:
			return ACadVersion.AC1027;
		}
	}

	private static void PlaceBox(BlockRecord br, SheetPlan p, out double x0, out double y0, out double x1, out double y1)
	{
		if (p != null && p.HasFrame)
		{
			x0 = p.FrameMinX;
			y0 = p.FrameMinY;
			x1 = p.FrameMaxX;
			y1 = p.FrameMaxY;
			if (x1 - x0 > 1.0 && y1 - y0 > 1.0)
			{
				return;
			}
		}
		SafeBox(br, out x0, out y0, out x1, out y1);
	}

	private static void SafeBox(BlockRecord br, out double x0, out double y0, out double x1, out double y1)
	{
		x0 = double.MaxValue;
		y0 = double.MaxValue;
		x1 = double.MinValue;
		y1 = double.MinValue;
		bool flag = false;
		foreach (Entity entity in br.Entities)
		{
			if (Box(entity, out var x2, out var y2, out var x3, out var y3))
			{
				if (x2 < x0)
				{
					x0 = x2;
				}
				if (y2 < y0)
				{
					y0 = y2;
				}
				if (x3 > x1)
				{
					x1 = x3;
				}
				if (y3 > y1)
				{
					y1 = y3;
				}
				flag = true;
			}
		}
		if (!flag)
		{
			x0 = (y0 = (x1 = (y1 = 0.0)));
		}
	}

	private static bool Box(Entity e, out double x0, out double y0, out double x1, out double y1)
	{
		x0 = (y0 = (x1 = (y1 = 0.0)));
		try
		{
			BoundingBox boundingBox = CadGeometry.Bounds(e);
			XYZ min = boundingBox.Min;
			XYZ max = boundingBox.Max;
			if (!Ok(min.X) || !Ok(min.Y) || !Ok(max.X) || !Ok(max.Y))
			{
				return false;
			}
			x0 = Math.Min(min.X, max.X);
			y0 = Math.Min(min.Y, max.Y);
			x1 = Math.Max(min.X, max.X);
			y1 = Math.Max(min.Y, max.Y);
			return true;
		}
		catch (Exception)
		{
			return false;
		}
	}

	private static bool Ok(double v)
	{
		return !double.IsNaN(v) && !double.IsInfinity(v) && Math.Abs(v) < 1000000000000.0;
	}

	private static double[] MakeBox(Entity e)
	{
		if (Box(e, out var x, out var y, out var x2, out var y2))
		{
			return new double[4] { x, y, x2, y2 };
		}
		if (Anchor(e, out var p) && Ok(p.X) && Ok(p.Y))
		{
			return new double[4] { p.X, p.Y, p.X, p.Y };
		}
		return null;
	}

	private static bool Anchor(Entity e, out XYZ p)
	{
		p = XYZ.Zero;
		try
		{
			if (e is Insert insert)
			{
				p = insert.InsertPoint;
				return true;
			}
			if (e is CadWipeoutBase cadWipeoutBase)
			{
				p = cadWipeoutBase.InsertPoint;
				return true;
			}
			if (e is Dimension { TextMiddlePoint: var textMiddlePoint } dimension)
			{
				p = ((Ok(textMiddlePoint.X) && Ok(textMiddlePoint.Y) && (textMiddlePoint.X != 0.0 || textMiddlePoint.Y != 0.0)) ? textMiddlePoint : dimension.DefinitionPoint);
				return true;
			}
			if (e is MText mText)
			{
				p = mText.InsertPoint;
				return true;
			}
			if (e is TextEntity textEntity)
			{
				p = textEntity.InsertPoint;
				return true;
			}
			if (e is Circle circle)
			{
				p = circle.Center;
				return true;
			}
			if (e is Arc arc)
			{
				p = arc.Center;
				return true;
			}
			if (e is Ellipse ellipse)
			{
				p = ellipse.Center;
				return true;
			}
			if (e is Line line)
			{
				p = line.StartPoint;
				return true;
			}
		}
		catch (Exception)
		{
		}
		return false;
	}

	private static ACadSharp.Objects.Layout MakeLayout(CadDocument doc, string name, int tabOrder)
	{
		ACadSharp.Objects.Layout layout = new ACadSharp.Objects.Layout(name, "*Paper_Space" + tabOrder.ToString("D2"))
		{
			TabOrder = tabOrder
		};
		doc.Layouts.Add(layout);
		return layout;
	}

	private static void DropDefaultLayout(CadDocument doc)
	{
		try
		{
			foreach (ACadSharp.Objects.Layout layout in doc.Layouts)
			{
				if (!string.Equals(layout.Name, "Layout1", StringComparison.OrdinalIgnoreCase))
				{
					continue;
				}
				if (layout.AssociatedBlock == null || !layout.AssociatedBlock.Entities.Any(e => !(e is Viewport)))
				{
					doc.Layouts.Remove(layout.Name);
				}
				break;
			}
		}
		catch (Exception)
		{
		}
	}

	private static void SetPaper(ACadSharp.Objects.Layout lay, double wMm, double hMm)
	{
		try
		{
			lay.PaperWidth = Math.Max(wMm, 10.0);
			lay.PaperHeight = Math.Max(hMm, 10.0);
			lay.UpdatePaperViewport();
		}
		catch (Exception)
		{
		}
	}

	private static string UniqueName(string want, HashSet<string> used, CadDocument doc)
	{
		string text = ExportCollector.Clean(want);
		if (string.IsNullOrEmpty(text))
		{
			text = "PYKHANG_BANVE";
		}
		string text2 = text;
		int num = 2;
		while (used.Contains(text2) || doc.BlockRecords.Contains(text2))
		{
			text2 = text + "_" + num.ToString("D3");
			num++;
			if (num > 99999)
			{
				text2 = text + "_" + Guid.NewGuid().ToString("N").Substring(0, 6);
				break;
			}
		}
		used.Add(text2);
		return text2;
	}

	private static string FreePath(string folder, string name, HashSet<string> used)
	{
		string text = Path.Combine(folder, name + ".dwg");
		int num = 2;
		while (used.Contains(text) || File.Exists(text))
		{
			text = Path.Combine(folder, name + "_" + num.ToString("D2") + ".dwg");
			num++;
		}
		used.Add(text);
		return text;
	}
}
