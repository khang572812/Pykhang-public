using System;
using System.Collections.Generic;
using ACadSharp;
using ACadSharp.Entities;
using ACadSharp.Tables;
using CSMath;

namespace Pykhang.CadPdf;

internal static class DwgExplode
{
	private const int MaxDepth = 6;

	private const int MaxBorn = 400000;

	public static int Run(BlockRecord space, SheetPlan plan, VieExportOptions opt, ExportReport report, bool frameAware)
	{
		if (space == null || opt == null || !opt.ExplodeBlocks)
		{
			return 0;
		}
		HashSet<string> title = plan?.TitleBlockLayers;
		HashSet<string> back = ((opt.KeepBackgroundBlocks && plan != null) ? plan.KeepBlockLayers : null);
		double[] frame = null;
		if (frameAware && plan != null && plan.HasFrame)
		{
			frame = new double[4] { plan.FrameMinX, plan.FrameMinY, plan.FrameMaxX, plan.FrameMaxY };
		}
		List<Insert> list = new List<Insert>();
		foreach (Entity entity in space.Entities)
		{
			if (entity is Insert { Block: not null } insert)
			{
				list.Add(insert);
			}
		}
		if (list.Count == 0)
		{
			return 0;
		}
		List<Entity> list2 = new List<Entity>();
		List<Insert> list3 = new List<Insert>();
		int num = 0;
		bool flag = false;
		foreach (Insert item in list)
		{
			if (Keep(item, title, back, frame))
			{
				report.BlocksKept++;
				continue;
			}
			if (list2.Count >= 400000)
			{
				flag = true;
				break;
			}
			if (Expand(item, list2, 0))
			{
				list3.Add(item);
				num++;
			}
		}
		foreach (Entity item2 in list2)
		{
			try
			{
				space.Entities.Add(item2);
			}
			catch (Exception)
			{
			}
		}
		foreach (Insert item3 in list3)
		{
			try
			{
				space.Entities.Remove(item3);
			}
			catch (Exception)
			{
			}
		}
		if (flag)
		{
			report.Errors.Add("Bản vẽ quá nặng để phá hết block — add-in dừng ở " + 400000.ToString("N0") + " đối tượng và giữ nguyên phần còn lại. Bật \"Giữ nguyên block của nền\" hoặc tắt hẳn việc phá block.");
		}
		return num;
	}

	private static bool Expand(Insert ins, List<Entity> born, int depth)
	{
		BlockRecord block = ins.Block;
		if (block == null)
		{
			return false;
		}
		Transform transform;
		try
		{
			transform = ins.GetTransform();
		}
		catch (Exception)
		{
			return false;
		}
		bool result = false;
		foreach (Entity entity2 in block.Entities)
		{
			Entity entity;
			try
			{
				entity = (Entity)entity2.Clone();
			}
			catch (Exception)
			{
				continue;
			}
			try
			{
				CadGeometry.Transform(entity, transform);
			}
			catch (Exception)
			{
			}
			Inherit(entity, ins);
			if (entity is Insert { Block: not null } insert && depth < 6 && Expand(insert, born, depth + 1))
			{
				result = true;
				continue;
			}
			born.Add(entity);
			result = true;
			if (born.Count >= 400000)
			{
				break;
			}
		}
		return result;
	}

	internal static void Inherit(Entity c, Insert ins)
	{
		try
		{
			if (c.Color.IsByBlock)
			{
				c.Color = ins.Color;
			}
		}
		catch (Exception)
		{
		}
		try
		{
			Layer layer = c.Layer;
			if ((layer == null || string.Equals(layer.Name, "0", StringComparison.Ordinal)) && ins.Layer != null)
			{
				c.Layer = ins.Layer;
			}
		}
		catch (Exception)
		{
		}
		try
		{
			if (c.LineWeight == LineWeightType.ByBlock)
			{
				c.LineWeight = ins.LineWeight;
			}
		}
		catch (Exception)
		{
		}
	}

	private static bool Keep(Insert ins, HashSet<string> title, HashSet<string> back, double[] frame)
	{
		if (Match(ins.Layer, title))
		{
			return true;
		}
		if (frame != null && IsFrame(ins, frame))
		{
			return true;
		}
		if (back != null && IsBackground(ins, back))
		{
			return true;
		}
		return false;
	}

	private static bool IsFrame(Insert ins, double[] f)
	{
		try
		{
			BoundingBox boundingBox = ins.GetBoundingBox();
			XYZ min = boundingBox.Min;
			XYZ max = boundingBox.Max;
			double num = Math.Abs(max.X - min.X);
			double num2 = Math.Abs(max.Y - min.Y);
			double num3 = f[2] - f[0];
			double num4 = f[3] - f[1];
			if (!(num3 > 1.0) || !(num4 > 1.0) || !(num > 1.0) || !(num2 > 1.0))
			{
				return false;
			}
			return Math.Abs(num - num3) <= num3 * 0.02 && Math.Abs(num2 - num4) <= num4 * 0.02;
		}
		catch (Exception)
		{
			return false;
		}
	}

	private static bool IsBackground(Insert ins, HashSet<string> keep)
	{
		if (keep == null || keep.Count == 0)
		{
			return false;
		}
		if (Match(ins.Layer, keep))
		{
			return true;
		}
		try
		{
			int num = 0;
			foreach (Entity entity in ins.Block.Entities)
			{
				if (Match(entity.Layer, keep))
				{
					return true;
				}
				if (++num > 40)
				{
					break;
				}
			}
		}
		catch (Exception)
		{
		}
		return false;
	}

	private static bool Match(Layer lay, HashSet<string> names)
	{
		if (names == null || names.Count == 0)
		{
			return false;
		}
		string text = lay?.Name;
		if (string.IsNullOrEmpty(text))
		{
			return false;
		}
		foreach (string name in names)
		{
			if (string.IsNullOrEmpty(name) || !text.StartsWith(name, StringComparison.OrdinalIgnoreCase))
			{
				continue;
			}
			return true;
		}
		return false;
	}
}
