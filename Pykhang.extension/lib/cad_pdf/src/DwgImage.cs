using System;
using System.Collections.Generic;
using System.IO;
using ACadSharp;
using ACadSharp.Entities;
using ACadSharp.Objects;
using ACadSharp.Tables;

namespace Pykhang.CadPdf;

internal static class DwgImage
{
	public const string Folder = "PYKHANG-anh";

	public static void Rebase(CadDocument doc, string srcDir, VieExportOptions opt, ExportReport report)
	{
		if (doc == null || opt == null || string.IsNullOrEmpty(opt.OutputFolder))
		{
			return;
		}
		List<ImageDefinition> list = new List<ImageDefinition>();
		try
		{
			foreach (ImageDefinition imageDefinition in doc.ImageDefinitions)
			{
				list.Add(imageDefinition);
			}
		}
		catch (Exception)
		{
		}
		if (list.Count == 0)
		{
			return;
		}
		string text = null;
		HashSet<ImageDefinition> hashSet = new HashSet<ImageDefinition>();
		foreach (ImageDefinition item in list)
		{
			string text2 = Locate(SafeName(item), srcDir);
			if (text2 == null)
			{
				hashSet.Add(item);
				continue;
			}
			if (text == null)
			{
				text = Path.Combine(opt.OutputFolder, "PYKHANG-anh");
				try
				{
					Directory.CreateDirectory(text);
				}
				catch (Exception ex2)
				{
					report.Fail("Tạo thư mục ảnh", ex2);
					return;
				}
			}
			string fileName = Path.GetFileName(text2);
			string text3 = Path.Combine(text, fileName);
			try
			{
				int suffix = 2;
				while (File.Exists(text3) && !SameContents(text2, text3))
				{
					fileName = Path.GetFileNameWithoutExtension(text2) + "_" + suffix++ + Path.GetExtension(text2);
					text3 = Path.Combine(text, fileName);
				}
				if (!File.Exists(text3))
				{
					File.Copy(text2, text3);
				}
			}
			catch (Exception)
			{
				hashSet.Add(item);
				continue;
			}
			try
			{
				item.FileName = ".\\PYKHANG-anh\\" + fileName;
				report.ImgKept++;
			}
			catch (Exception)
			{
				hashSet.Add(item);
			}
		}
		if (hashSet.Count > 0)
		{
			Drop(doc, hashSet, report);
		}
	}

	private static bool SameContents(string first, string second)
	{
		if (new FileInfo(first).Length != new FileInfo(second).Length) return false;
		using var a = File.OpenRead(first);
		using var b = File.OpenRead(second);
		return Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(a)) ==
			Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(b));
	}

	private static void Drop(CadDocument doc, HashSet<ImageDefinition> dead, ExportReport report)
	{
		List<BlockRecord> list = new List<BlockRecord>();
		try
		{
			foreach (BlockRecord blockRecord in doc.BlockRecords)
			{
				list.Add(blockRecord);
			}
		}
		catch (Exception)
		{
		}
		foreach (BlockRecord item in list)
		{
			List<Entity> list2 = new List<Entity>();
			try
			{
				foreach (Entity entity in item.Entities)
				{
					if (entity is CadWipeoutBase cadWipeoutBase)
					{
						ImageDefinition imageDefinition = null;
						try
						{
							imageDefinition = cadWipeoutBase.Definition;
						}
						catch (Exception)
						{
						}
						if ((imageDefinition == null || dead.Contains(imageDefinition)) && (imageDefinition != null || entity is RasterImage))
						{
							list2.Add(entity);
						}
					}
				}
			}
			catch (Exception)
			{
			}
			foreach (Entity item2 in list2)
			{
				try
				{
					item.Entities.Remove(item2);
					report.ImgLost++;
				}
				catch (Exception)
				{
				}
			}
		}
	}

	private static string SafeName(ImageDefinition d)
	{
		try
		{
			return d.FileName;
		}
		catch (Exception)
		{
			return null;
		}
	}

	private static string Locate(string raw, string baseDir)
	{
		if (string.IsNullOrEmpty(raw))
		{
			return null;
		}
		string text = raw.Trim().Replace('/', '\\');
		if (text.Length == 0)
		{
			return null;
		}
		List<string> list = new List<string>();
		list.Add(text);
		string text2 = null;
		try
		{
			text2 = Path.GetFileName(text);
		}
		catch (Exception)
		{
		}
		if (!string.IsNullOrEmpty(baseDir))
		{
			try
			{
				list.Add(Path.Combine(baseDir, text.TrimStart('.', '\\')));
			}
			catch (Exception)
			{
			}
			if (!string.IsNullOrEmpty(text2))
			{
				try
				{
					list.Add(Path.Combine(baseDir, text2));
				}
				catch (Exception)
				{
				}
			}
		}
		foreach (string item in list)
		{
			try
			{
				if (!string.IsNullOrEmpty(item) && File.Exists(item))
				{
					return item;
				}
			}
			catch (Exception)
			{
			}
		}
		return null;
	}
}
