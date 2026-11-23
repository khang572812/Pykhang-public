using System;
using System.Collections.Generic;
using System.IO;
using ACadSharp;
using ACadSharp.Blocks;
using ACadSharp.Entities;
using ACadSharp.IO;
using ACadSharp.Tables;
using CSMath;

namespace Pykhang.CadPdf;

internal static class DwgXref
{
	private const int MaxDepth = 3;

	private const int MaxCache = 8;

	private static readonly Dictionary<string, CadDocument> _cache = new Dictionary<string, CadDocument>(StringComparer.OrdinalIgnoreCase);

	public static void Clear()
	{
		try
		{
			_cache.Clear();
		}
		catch (Exception)
		{
		}
	}

	public static void Resolve(CadDocument doc, string baseDir, ExportReport report)
	{
		Resolve(doc, baseDir, report, 0);
	}

	private static void Resolve(CadDocument doc, string baseDir, ExportReport report, int depth)
	{
		if (doc == null || depth > 3)
		{
			return;
		}
		List<BlockRecord> list = new List<BlockRecord>();
		try
		{
			foreach (BlockRecord blockRecord in doc.BlockRecords)
			{
				if (IsXref(blockRecord))
				{
					list.Add(blockRecord);
				}
			}
		}
		catch (Exception)
		{
		}
		if (list.Count == 0)
		{
			return;
		}
		HashSet<BlockRecord> hashSet = new HashSet<BlockRecord>();
		HashSet<BlockRecord> hashSet2 = new HashSet<BlockRecord>();
		foreach (BlockRecord item2 in list)
		{
			string item = NameOf(item2);
			if (Fill(item2, baseDir, report, depth))
			{
				hashSet.Add(item2);
				if (depth == 0)
				{
					report.XrefBound++;
				}
			}
			else
			{
				hashSet2.Add(item2);
				if (depth == 0)
				{
					report.XrefDead++;
					if (report.XrefDeadNames.Count < 6)
					{
						report.XrefDeadNames.Add(item);
					}
				}
			}
			Unmark(item2);
		}
		List<BlockRecord> list2 = new List<BlockRecord>();
		foreach (BlockRecord item3 in list)
		{
			list2.Add(item3);
		}
		try
		{
			foreach (BlockRecord blockRecord2 in doc.BlockRecords)
			{
				if (!hashSet.Contains(blockRecord2) && !hashSet2.Contains(blockRecord2))
				{
					list2.Add(blockRecord2);
				}
			}
		}
		catch (Exception)
		{
		}
		foreach (BlockRecord item4 in list2)
		{
			Swap(item4, hashSet, hashSet2);
		}
		foreach (BlockRecord item5 in hashSet)
		{
			try
			{
				item5.Entities.Clear();
			}
			catch (Exception)
			{
			}
		}
	}

	private static bool Fill(BlockRecord br, string baseDir, ExportReport report, int depth)
	{
		try
		{
			if (br.Entities.Count > 0)
			{
				return true;
			}
		}
		catch (Exception)
		{
		}
		if (depth >= 3)
		{
			return false;
		}
		Block block = null;
		try
		{
			block = br.BlockEntity;
		}
		catch (Exception)
		{
		}
		if (block == null)
		{
			return false;
		}
		string text = Locate(block.XRefPath, baseDir);
		if (text == null)
		{
			return false;
		}
		CadDocument cadDocument = Open(text, report, depth);
		if (cadDocument == null)
		{
			return false;
		}
		int num = 0;
		try
		{
			foreach (Entity entity in cadDocument.ModelSpace.Entities)
			{
				Entity item;
				try
				{
					item = (Entity)entity.Clone();
				}
				catch (Exception)
				{
					continue;
				}
				try
				{
					br.Entities.Add(item);
					num++;
				}
				catch (Exception)
				{
				}
			}
		}
		catch (Exception)
		{
		}
		return num > 0;
	}

	private static CadDocument Open(string path, ExportReport report, int depth)
	{
		if (_cache.TryGetValue(path, out var value))
		{
			return value;
		}
		CadDocument cadDocument = null;
		try
		{
			using DwgReader dwgReader = new DwgReader(path);
			cadDocument = dwgReader.Read();
		}
		catch (Exception)
		{
			cadDocument = null;
		}
		if (cadDocument == null)
		{
			return null;
		}
		try
		{
			cadDocument.UpdateCollections(createDictionaries: true, createDefaults: true);
		}
		catch (Exception)
		{
		}
		string baseDir = null;
		try
		{
			baseDir = Path.GetDirectoryName(path);
		}
		catch (Exception)
		{
		}
		try
		{
			Resolve(cadDocument, baseDir, report, depth + 1);
		}
		catch (Exception)
		{
		}
		if (_cache.Count < 8)
		{
			try
			{
				_cache[path] = cadDocument;
			}
			catch (Exception)
			{
			}
		}
		return cadDocument;
	}

	private static void Swap(BlockRecord space, HashSet<BlockRecord> live, HashSet<BlockRecord> dead)
	{
		if (space == null)
		{
			return;
		}
		List<Insert> list = new List<Insert>();
		try
		{
			foreach (Entity entity in space.Entities)
			{
				if (entity is Insert { Block: not null } insert && (live.Contains(insert.Block) || dead.Contains(insert.Block)))
				{
					list.Add(insert);
				}
			}
		}
		catch (Exception)
		{
		}
		if (list.Count == 0)
		{
			return;
		}
		List<Entity> list2 = new List<Entity>();
		foreach (Insert item in list)
		{
			if (live.Contains(item.Block))
			{
				Lift(item, list2);
			}
			try
			{
				space.Entities.Remove(item);
			}
			catch (Exception)
			{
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
	}

	private static void Lift(Insert ins, List<Entity> born)
	{
		BlockRecord block = ins.Block;
		if (block == null)
		{
			return;
		}
		Transform transform;
		try
		{
			transform = ins.GetTransform();
		}
		catch (Exception)
		{
			return;
		}
		try
		{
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
				DwgExplode.Inherit(entity, ins);
				born.Add(entity);
			}
		}
		catch (Exception)
		{
		}
	}

	private static bool IsXref(BlockRecord br)
	{
		try
		{
			Block blockEntity = br.BlockEntity;
			if (blockEntity == null)
			{
				return false;
			}
			if ((blockEntity.Flags & (BlockTypeFlags.XRef | BlockTypeFlags.XRefOverlay)) != BlockTypeFlags.None)
			{
				return true;
			}
			return !string.IsNullOrEmpty(blockEntity.XRefPath) && blockEntity.XRefPath.Trim().Length > 0;
		}
		catch (Exception)
		{
			return false;
		}
	}

	private static void Unmark(BlockRecord br)
	{
		try
		{
			Block blockEntity = br.BlockEntity;
			if (blockEntity != null)
			{
				blockEntity.XRefPath = string.Empty;
				blockEntity.Flags &= ~(BlockTypeFlags.XRef | BlockTypeFlags.XRefOverlay | BlockTypeFlags.XRefDependent | BlockTypeFlags.XRefResolved);
				blockEntity.IsUnloaded = false;
			}
		}
		catch (Exception)
		{
		}
		try
		{
			br.IsUnloaded = false;
		}
		catch (Exception)
		{
		}
	}

	private static string NameOf(BlockRecord br)
	{
		try
		{
			return string.IsNullOrEmpty(br.Name) ? "(không tên)" : br.Name;
		}
		catch (Exception)
		{
			return "(không tên)";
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
		Add(list, text);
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
			string path = text.TrimStart('.', '\\');
			try
			{
				Add(list, Path.Combine(baseDir, path));
			}
			catch (Exception)
			{
			}
			if (!string.IsNullOrEmpty(text2))
			{
				try
				{
					Add(list, Path.Combine(baseDir, text2));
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
				if (File.Exists(item))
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

	private static void Add(List<string> list, string p)
	{
		if (!string.IsNullOrEmpty(p))
		{
			list.Add(p);
			if (!p.EndsWith(".dwg", StringComparison.OrdinalIgnoreCase))
			{
				list.Add(p + ".dwg");
			}
		}
	}
}
