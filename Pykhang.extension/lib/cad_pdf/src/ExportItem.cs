using System.IO;
using System.Text;
using Autodesk.Revit.DB;

namespace Pykhang.CadPdf;

public sealed class ExportItem
{
	public ElementId Id;

	public string Number = string.Empty;

	public string Name = string.Empty;

	public bool IsSheet;

	public string ScaleText = string.Empty;

	public int Order;

	public string SafeFileName
	{
		get
		{
			string s = (string.IsNullOrEmpty(Number) ? Name : (Number + " - " + Name));
			return Sanitize(s);
		}
	}

	public static string Sanitize(string s)
	{
		if (string.IsNullOrEmpty(s))
		{
			return "BanVe";
		}
		char[] invalidFileNameChars = Path.GetInvalidFileNameChars();
		StringBuilder stringBuilder = new StringBuilder(s.Length);
		foreach (char c in s)
		{
			bool flag = true;
			for (int j = 0; j < invalidFileNameChars.Length; j++)
			{
				if (invalidFileNameChars[j] == c)
				{
					flag = false;
					break;
				}
			}
			stringBuilder.Append(flag ? c : '_');
		}
		string text = stringBuilder.ToString().Trim().TrimEnd('.');
		return (text.Length == 0) ? "BanVe" : text;
	}
}
