using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;

namespace Pykhang.CadPdf;

internal static class AcadConsole
{
	private static string _cached;

	private static bool _searched;

	public static bool Available => Find() != null;

	public static string Find()
	{
		if (_searched)
		{
			return _cached;
		}
		_searched = true;
		List<string> list = new List<string>();
		string[] array = new string[3]
		{
			Environment.GetEnvironmentVariable("ProgramFiles"),
			Environment.GetEnvironmentVariable("ProgramW6432"),
			Environment.GetEnvironmentVariable("ProgramFiles(x86)")
		};
		foreach (string text in array)
		{
			if (!string.IsNullOrEmpty(text) && !list.Contains(text))
			{
				list.Add(text);
			}
		}
		string cached = null;
		string strB = string.Empty;
		foreach (string item in list)
		{
			string path = Path.Combine(item, "Autodesk");
			if (!Directory.Exists(path))
			{
				continue;
			}
			string[] directories;
			try
			{
				directories = Directory.GetDirectories(path, "AutoCAD*");
			}
			catch (Exception)
			{
				continue;
			}
			string[] array2 = directories;
			foreach (string text2 in array2)
			{
				string text3 = Path.Combine(text2, "accoreconsole.exe");
				if (File.Exists(text3))
				{
					string name = new DirectoryInfo(text2).Name;
					if (string.CompareOrdinal(name, strB) > 0)
					{
						strB = name;
						cached = text3;
					}
				}
			}
		}
		_cached = cached;
		return _cached;
	}

	public static int Certify(IEnumerable<string> files, bool purge, ExportReport report, Action<int, int, string> progress)
	{
		string text = Find();
		if (text == null)
		{
			return 0;
		}
		List<string> list = new List<string>(files);
		if (list.Count == 0)
		{
			return 0;
		}
		string text2 = Path.Combine(Path.GetTempPath(), "vie_certify_" + Guid.NewGuid().ToString("N") + ".scr");
		try
		{
			File.WriteAllText(text2, Script(purge), Encoding.ASCII);
		}
		catch (Exception ex)
		{
			report.Fail("Tạo script AutoCAD", ex);
			return 0;
		}
		int num = 0;
		try
		{
			for (int i = 0; i < list.Count; i++)
			{
				progress?.Invoke(i + 1, list.Count, Path.GetFileName(list[i]));
				if (RunOne(text, list[i], text2, report))
				{
					num++;
				}
			}
		}
		finally
		{
			try
			{
				File.Delete(text2);
			}
			catch (Exception)
			{
			}
		}
		return num;
	}

	private static string Script(bool purge)
	{
		StringBuilder stringBuilder = new StringBuilder();
		stringBuilder.AppendLine("_.FILEDIA");
		stringBuilder.AppendLine("0");
		stringBuilder.AppendLine("_.AUDIT");
		stringBuilder.AppendLine("_Y");
		if (purge)
		{
			stringBuilder.AppendLine("_.-PURGE");
			stringBuilder.AppendLine("_A");
			stringBuilder.AppendLine("*");
			stringBuilder.AppendLine("_N");
		}
		stringBuilder.AppendLine("_.QSAVE");
		stringBuilder.AppendLine("_.QUIT");
		stringBuilder.AppendLine("_Y");
		return stringBuilder.ToString();
	}

	private static bool RunOne(string exe, string dwg, string scr, ExportReport report)
	{
		try
		{
			ProcessStartInfo processStartInfo = new ProcessStartInfo(exe);
			processStartInfo.Arguments = "/i \"" + dwg + "\" /s \"" + scr + "\"";
			processStartInfo.UseShellExecute = false;
			processStartInfo.CreateNoWindow = true;
			processStartInfo.WindowStyle = ProcessWindowStyle.Hidden;
			processStartInfo.RedirectStandardOutput = true;
			processStartInfo.RedirectStandardError = true;
			processStartInfo.WorkingDirectory = Path.GetDirectoryName(dwg) ?? Path.GetTempPath();
			ProcessStartInfo startInfo = processStartInfo;
			using Process process = Process.Start(startInfo);
			if (process == null)
			{
				return false;
			}
			var stdout = process.StandardOutput.ReadToEndAsync();
			var stderr = process.StandardError.ReadToEndAsync();
			if (!process.WaitForExit(180000))
			{
				try
				{
					process.Kill();
				}
				catch (Exception)
				{
				}
				report.Errors.Add("AutoCAD quá thời gian kiểm tra: " + Path.GetFileName(dwg));
				return false;
			}
			if (process.ExitCode != 0) report.Errors.Add("AutoCAD không kiểm tra được " + Path.GetFileName(dwg) + ": " + stderr.GetAwaiter().GetResult());
			return process.ExitCode == 0;
		}
		catch (Exception ex2)
		{
			report.Fail("AutoCAD – " + Path.GetFileName(dwg), ex2);
			return false;
		}
	}
}
