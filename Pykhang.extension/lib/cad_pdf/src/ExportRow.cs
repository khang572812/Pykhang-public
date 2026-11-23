using System.ComponentModel;
using Pykhang.CadPdf;

namespace Pykhang.CadPdf.UI;

public sealed class ExportRow : INotifyPropertyChanged
{
	public ExportItem Item;

	private bool _sel = true;

	private int _no;

	public bool Sel
	{
		get
		{
			return _sel;
		}
		set
		{
			_sel = value;
			Pc("Sel");
		}
	}

	public string Number => (Item != null) ? Item.Number : string.Empty;

	public string Name => (Item != null) ? Item.Name : string.Empty;

	public string ScaleText => (Item != null) ? Item.ScaleText : string.Empty;

	public int No
	{
		get
		{
			return _no;
		}
		set
		{
			_no = value;
			Pc("No");
		}
	}

	public event PropertyChangedEventHandler PropertyChanged;

	private void Pc(string n)
	{
		if (this.PropertyChanged != null)
		{
			this.PropertyChanged(this, new PropertyChangedEventArgs(n));
		}
	}
}
