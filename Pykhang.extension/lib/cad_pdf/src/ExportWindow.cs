using System;
using System.Collections;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Drawing;
using Point = System.Windows.Point;
using System.IO;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Data;
using System.Windows.Forms;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Effects;
using Pykhang.CadPdf;

namespace Pykhang.CadPdf.UI;

public sealed class ExportWindow : Window
{
	// Persist only UI values. Sheet identities, searches and print sets are document-specific.
	public string CaptureUiState()
	{
		var values = new System.Collections.Generic.Dictionary<string, string>();
		foreach (var field in GetType().GetFields(System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic))
		{
			if (field.Name == "_find" || field.Name == "_setBox") continue;
			var control = field.GetValue(this);
			if (control is System.Windows.Controls.TextBox t) values[field.Name] = t.Text;
			else if (control is System.Windows.Controls.ComboBox c) values[field.Name] = c.SelectedIndex.ToString();
			else if (control is System.Windows.Controls.CheckBox b) values[field.Name] = (b.IsChecked == true).ToString();
		}
		values["_cadRgb"] = _cadRgb.ToString();
		values["_rvtRgb"] = _rvtRgb.ToString();
		return System.Text.Json.JsonSerializer.Serialize(values);
	}

	public void RestoreUiState(string json)
	{
		if (string.IsNullOrWhiteSpace(json)) return;
		System.Collections.Generic.Dictionary<string, string> values;
		try { values = System.Text.Json.JsonSerializer.Deserialize<System.Collections.Generic.Dictionary<string, string>>(json); }
		catch (System.Text.Json.JsonException) { return; }
		if (values == null) return;
		foreach (var field in GetType().GetFields(System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic))
		{
			if (field.Name == "_find" || field.Name == "_setBox" || !values.TryGetValue(field.Name, out string value)) continue;
			var control = field.GetValue(this);
			if (control is System.Windows.Controls.TextBox t) t.Text = value ?? "";
			else if (control is System.Windows.Controls.ComboBox c && int.TryParse(value, out int i) && i >= 0 && i < c.Items.Count) c.SelectedIndex = i;
			else if (control is System.Windows.Controls.CheckBox b && bool.TryParse(value, out bool check)) b.IsChecked = check;
		}
		if (values.TryGetValue("_cadRgb", out string rgb) && int.TryParse(rgb, out int color)) _cadRgb = Math.Clamp(color, 0, 0xFFFFFF);
		if (values.TryGetValue("_rvtRgb", out rgb) && int.TryParse(rgb, out color)) _rvtRgb = Math.Clamp(color, 0, 0xFFFFFF);
		if (_cadColor != null) _cadColor.Background = new SolidColorBrush(System.Windows.Media.Color.FromRgb((byte)(_cadRgb >> 16), (byte)(_cadRgb >> 8), (byte)_cadRgb));
		if (_rvtColor != null) _rvtColor.Background = new SolidColorBrush(System.Windows.Media.Color.FromRgb((byte)(_rvtRgb >> 16), (byte)(_rvtRgb >> 8), (byte)_rvtRgb));
		SyncMode();
	}
	private readonly List<ExportItem> _sheets;

	private readonly List<ExportItem> _views;

	private readonly ExportItem _current;

	private readonly List<ExportCollector.SheetSetInfo> _sets;

	private readonly ObservableCollection<ExportRow> _rows = new ObservableCollection<ExportRow>();

	private ICollectionView _view;

	private bool _quiet;

	private System.Windows.Controls.ListView _list;

	private System.Windows.Controls.TextBox _find;

	private System.Windows.Controls.ComboBox _setBox;

	private System.Windows.Controls.RadioButton _srcSheet;

	private System.Windows.Controls.RadioButton _srcView;

	private System.Windows.Controls.RadioButton _srcNow;

	private TextBlock _status;

	private TextBlock _count;

	private System.Windows.Controls.Button _btnCad;

	private System.Windows.Controls.Button _btnPdf;

	private UIElement _paneCad;

	private UIElement _panePdf;

	private System.Windows.Controls.ComboBox _mode;

	private System.Windows.Controls.ComboBox _dwgVer;

	private System.Windows.Controls.ComboBox _engine;

	private System.Windows.Controls.ComboBox _cadLink;

	private System.Windows.Controls.ComboBox _rvtLink;

	private System.Windows.Controls.TextBox _folder;

	private System.Windows.Controls.TextBox _merged;

	private System.Windows.Controls.TextBox _layoutName;

	private System.Windows.Controls.TextBox _prefix;

	private System.Windows.Controls.TextBox _suffix;

	private System.Windows.Controls.TextBox _gap;

	private System.Windows.Controls.TextBox _cols;

	private System.Windows.Controls.CheckBox _trueColor;

	private System.Windows.Controls.CheckBox _byEntity;

	private System.Windows.Controls.CheckBox _mergeLines;

	private System.Windows.Controls.CheckBox _audit;

	private System.Windows.Controls.CheckBox _trim;

	private System.Windows.Controls.CheckBox _border;

	private System.Windows.Controls.CheckBox _wrap;

	private System.Windows.Controls.CheckBox _explode;

	private System.Windows.Controls.CheckBox _keepBg;

	private System.Windows.Controls.Button _cadColor;

	private System.Windows.Controls.Button _rvtColor;

	private int _cadRgb = 8421504;

	private int _rvtRgb = 8421504;

	private System.Windows.Controls.CheckBox _pdfCombine;

	private System.Windows.Controls.CheckBox _pdfCrop;

	private System.Windows.Controls.CheckBox _pdfScope;

	private System.Windows.Controls.CheckBox _pdfRef;

	private System.Windows.Controls.CheckBox _pdfTags;

	private System.Windows.Controls.CheckBox _pdfMask;

	private System.Windows.Controls.ComboBox _pdfDpi;

	private System.Windows.Controls.ComboBox _pdfInk;

	private System.Windows.Controls.ComboBox _pdfRaster;

	private System.Windows.Controls.ComboBox _pdfPaper;

	private System.Windows.Controls.ComboBox _pdfOrient;

	private System.Windows.Controls.TextBox _pdfName;

	private System.Windows.Controls.TextBox _pdfPrefix;

	private System.Windows.Controls.TextBox _pdfSuffix;

	private static readonly System.Windows.Media.Brush TabOnFill = MakeOnFill();

	private static readonly System.Windows.Media.Brush TabOnEdge = Frz(System.Windows.Media.Color.FromRgb(230, byte.MaxValue, 140));

	private static readonly System.Windows.Media.Brush TabOnInk = Frz(System.Windows.Media.Color.FromRgb(11, 36, 8));

	private static readonly DependencyProperty ToggleButton_IsChecked = ToggleButton.IsCheckedProperty;

	public string Choice { get; private set; }

	public VieExportOptions Options { get; private set; }

	public ExportWindow(List<ExportItem> sheets, List<ExportItem> views, ExportItem current, List<ExportCollector.SheetSetInfo> sets, string startFolder)
	{
		_sheets = sheets ?? new List<ExportItem>();
		_views = views ?? new List<ExportItem>();
		_current = current;
		_sets = sets ?? new List<ExportCollector.SheetSetInfo>();
		Build(startFolder);
		Fill(0);
	}

	private void Build(string startFolder)
	{
		base.Title = "Pykhang – Xuất CAD / PDF";
		base.Width = 1300.0;
		base.Height = 720.0;
		base.MinWidth = 1120.0;
		base.MinHeight = 600.0;
		base.WindowStartupLocation = WindowStartupLocation.CenterScreen;
		base.ShowInTaskbar = false;
		Grid grid = new Grid();
		grid.RowDefinitions.Add(new RowDefinition
		{
			Height = GridLength.Auto
		});
		grid.RowDefinitions.Add(new RowDefinition
		{
			Height = new GridLength(1.0, GridUnitType.Star)
		});
		UIElement element = BuildToolbar();
		Grid.SetRow(element, 0);
		grid.Children.Add(element);
		Grid grid2 = new Grid
		{
			Margin = new Thickness(0.0, 8.0, 0.0, 0.0)
		};
		grid2.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = new GridLength(1.25, GridUnitType.Star)
		});
		grid2.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = new GridLength(12.0)
		});
		grid2.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = new GridLength(1.0, GridUnitType.Star)
		});
		UIElement element2 = BuildList();
		Grid.SetColumn(element2, 0);
		grid2.Children.Add(element2);
		UIElement element3 = BuildPanes(startFolder);
		Grid.SetColumn(element3, 2);
		grid2.Children.Add(element3);
		Grid.SetRow(grid2, 1);
		grid.Children.Add(grid2);
		_status = new TextBlock
		{
			Foreground = Ocean.Muted,
			FontSize = 11.5,
			VerticalAlignment = VerticalAlignment.Center,
			TextTrimming = TextTrimming.CharacterEllipsis
		};
		System.Windows.Controls.Button button = Theme.Btn("Đóng", primary: false);
		button.Click += delegate
		{
			Choice = null;
			base.DialogResult = false;
			Close();
		};
		System.Windows.Controls.Button button2 = Theme.Btn("Xuất PDF", primary: false);
		button2.Click += delegate
		{
			Go("pdf");
		};
		System.Windows.Controls.Button button3 = Theme.Btn("Xuất CAD", primary: true);
		button3.Click += delegate
		{
			Go("cad");
		};
		base.Content = Shell.FrameStatus(this, "Xuất CAD / PDF", "EXPORT CAD · PDF", grid, _status, button, button2, button3);
	}

	private UIElement BuildToolbar()
	{
		StackPanel stackPanel = new StackPanel
		{
			Orientation = System.Windows.Controls.Orientation.Horizontal
		};
		_srcSheet = new System.Windows.Controls.RadioButton
		{
			Content = "Sheet",
			IsChecked = true,
			Margin = new Thickness(0.0, 0.0, 10.0, 0.0),
			VerticalAlignment = VerticalAlignment.Center
		};
		_srcView = new System.Windows.Controls.RadioButton
		{
			Content = "View",
			Margin = new Thickness(0.0, 0.0, 10.0, 0.0),
			VerticalAlignment = VerticalAlignment.Center
		};
		_srcNow = new System.Windows.Controls.RadioButton
		{
			Content = "Hiện hành",
			Margin = new Thickness(0.0, 0.0, 14.0, 0.0),
			VerticalAlignment = VerticalAlignment.Center
		};
		Ocean.StyleRadio(_srcSheet);
		Ocean.StyleRadio(_srcView);
		Ocean.StyleRadio(_srcNow);
		_srcNow.IsEnabled = _current != null;
		_srcNow.ToolTip = ((_current != null) ? ("Chỉ xuất đúng cái đang mở trên màn hình Revit: " + (_current.IsSheet ? "sheet " : "view ") + _current.SafeFileName) : "Cái đang mở không xuất được — bảng thống kê, legend hay view mẫu.");
		_srcSheet.Checked += delegate
		{
			Fill(0);
		};
		_srcView.Checked += delegate
		{
			Fill(1);
		};
		_srcNow.Checked += delegate
		{
			Fill(2);
		};
		stackPanel.Children.Add(_srcSheet);
		stackPanel.Children.Add(_srcView);
		stackPanel.Children.Add(_srcNow);
		stackPanel.Children.Add(Cap("Bộ bản vẽ"));
		_setBox = Theme.Combo(180.0);
		_setBox.Margin = new Thickness(0.0, 0.0, 14.0, 0.0);
		_setBox.Items.Add("— Tất cả —");
		foreach (ExportCollector.SheetSetInfo set in _sets)
		{
			_setBox.Items.Add(set.Name);
		}
		_setBox.SelectedIndex = 0;
		_setBox.IsEnabled = _sets.Count > 0;
		_setBox.ToolTip = ((_sets.Count > 0) ? "Các bộ đã lưu sẵn trong hộp thoại In / Export của Revit." : "Model này chưa lưu bộ bản vẽ nào trong hộp thoại In của Revit.");
		_setBox.SelectionChanged += delegate
		{
			ApplySet();
		};
		stackPanel.Children.Add(_setBox);
		stackPanel.Children.Add(Cap("Tìm kiếm"));
		_find = Theme.In(string.Empty, 180.0);
		_find.Margin = new Thickness(0.0, 0.0, 14.0, 0.0);
		_find.TextChanged += delegate
		{
			if (_view != null)
			{
				_view.Refresh();
			}
			UpdateCount();
		};
		stackPanel.Children.Add(_find);
		stackPanel.Children.Add(Chip("Chọn hết", delegate
		{
			SetAll(on: true);
		}));
		stackPanel.Children.Add(Chip("Bỏ hết", delegate
		{
			SetAll(on: false);
		}));
		stackPanel.Children.Add(Chip("Đảo", Invert));
		StackPanel stackPanel2 = new StackPanel
		{
			Orientation = System.Windows.Controls.Orientation.Horizontal,
			Margin = new Thickness(0.0, 8.0, 0.0, 0.0)
		};
		stackPanel2.Children.Add(Chip("▲ Lên", delegate
		{
			Move(-1);
		}));
		stackPanel2.Children.Add(Chip("▼ Xuống", delegate
		{
			Move(1);
		}));
		stackPanel2.Children.Add(Chip("Sắp theo số hiệu", SortByNumber));
		stackPanel2.Children.Add(new TextBlock
		{
			Text = "Thứ tự trong bảng là thứ tự xếp trái → phải khi gộp file CAD.",
			Foreground = Ocean.Dim,
			FontSize = 11.0,
			VerticalAlignment = VerticalAlignment.Center,
			Margin = new Thickness(6.0, 0.0, 0.0, 0.0)
		});
		StackPanel stackPanel3 = new StackPanel();
		stackPanel3.Children.Add(stackPanel);
		stackPanel3.Children.Add(stackPanel2);
		_btnCad = Tab("CAD", delegate
		{
			ShowPane(cad: true);
		});
		_btnPdf = Tab("PDF", delegate
		{
			ShowPane(cad: false);
		});
		_btnPdf.Margin = new Thickness(0.0);
		StackPanel stackPanel4 = new StackPanel
		{
			Orientation = System.Windows.Controls.Orientation.Horizontal,
			HorizontalAlignment = System.Windows.HorizontalAlignment.Right,
			VerticalAlignment = VerticalAlignment.Center,
			Margin = new Thickness(14.0, 0.0, 0.0, 0.0)
		};
		stackPanel4.Children.Add(_btnCad);
		stackPanel4.Children.Add(_btnPdf);
		Grid grid = new Grid();
		grid.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = new GridLength(1.0, GridUnitType.Star)
		});
		grid.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = GridLength.Auto
		});
		Grid.SetColumn(stackPanel3, 0);
		grid.Children.Add(stackPanel3);
		Grid.SetColumn(stackPanel4, 1);
		grid.Children.Add(stackPanel4);
		return new Border
		{
			Child = grid,
			Background = Ocean.ChipBg,
			BorderBrush = Ocean.CardBorder,
			BorderThickness = new Thickness(1.0),
			CornerRadius = new CornerRadius(10.0),
			Padding = new Thickness(12.0, 10.0, 12.0, 10.0)
		};
	}

	private static System.Windows.Media.Brush MakeOnFill()
	{
		//IL_0019: Unknown result type (might be due to invalid IL or missing references)
		//IL_0037: Unknown result type (might be due to invalid IL or missing references)
		LinearGradientBrush linearGradientBrush = new LinearGradientBrush
		{
			StartPoint = new Point(0.0, 0.0),
			EndPoint = new Point(0.0, 1.0)
		};
		linearGradientBrush.GradientStops.Add(new GradientStop(System.Windows.Media.Color.FromRgb(216, 249, 99), 0.0));
		linearGradientBrush.GradientStops.Add(new GradientStop(System.Windows.Media.Color.FromRgb(166, 220, 37), 1.0));
		((Freezable)linearGradientBrush).Freeze();
		return linearGradientBrush;
	}

	private static System.Windows.Media.Brush Frz(System.Windows.Media.Color c)
	{
		SolidColorBrush solidColorBrush = new SolidColorBrush(c);
		((Freezable)solidColorBrush).Freeze();
		return solidColorBrush;
	}

	private static System.Windows.Controls.Button Tab(string text, Action act)
	{
		FrameworkElementFactory frameworkElementFactory = new FrameworkElementFactory(typeof(Border));
		frameworkElementFactory.Name = "face";
		frameworkElementFactory.SetValue(Border.CornerRadiusProperty, new CornerRadius(9.0));
		frameworkElementFactory.SetValue(Border.BackgroundProperty, new TemplateBindingExtension(System.Windows.Controls.Control.BackgroundProperty));
		frameworkElementFactory.SetValue(Border.BorderBrushProperty, new TemplateBindingExtension(System.Windows.Controls.Control.BorderBrushProperty));
		frameworkElementFactory.SetValue(Border.BorderThicknessProperty, new Thickness(1.4));
		frameworkElementFactory.SetValue(Border.PaddingProperty, new Thickness(20.0, 7.0, 20.0, 7.0));
		FrameworkElementFactory frameworkElementFactory2 = new FrameworkElementFactory(typeof(ContentPresenter));
		frameworkElementFactory2.SetValue(FrameworkElement.HorizontalAlignmentProperty, System.Windows.HorizontalAlignment.Center);
		frameworkElementFactory2.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
		frameworkElementFactory.AppendChild(frameworkElementFactory2);
		System.Windows.Controls.Button button = new System.Windows.Controls.Button();
		button.Content = text;
		button.Template = new ControlTemplate(typeof(System.Windows.Controls.Button))
		{
			VisualTree = frameworkElementFactory
		};
		button.FontSize = 14.0;
		button.FontWeight = FontWeights.SemiBold;
		button.MinWidth = 92.0;
		button.Height = 34.0;
		button.Margin = new Thickness(0.0, 0.0, 8.0, 0.0);
		button.Cursor = System.Windows.Input.Cursors.Hand;
		button.FontFamily = Ocean.Font;
		System.Windows.Controls.Button button2 = button;
		button2.Click += delegate
		{
			act();
		};
		return button2;
	}

	private static void SetTab(System.Windows.Controls.Button b, bool on)
	{
		if (b != null)
		{
			if (on)
			{
				b.Background = TabOnFill;
				b.BorderBrush = TabOnEdge;
				b.Foreground = TabOnInk;
				b.Effect = new DropShadowEffect
				{
					Color = System.Windows.Media.Color.FromRgb(196, 242, 62),
					BlurRadius = 20.0,
					ShadowDepth = 0.0,
					Opacity = 0.85
				};
			}
			else
			{
				b.Background = Ocean.ChipBg;
				b.BorderBrush = Ocean.BorderBr;
				b.Foreground = Ocean.Muted;
				b.Effect = null;
			}
		}
	}

	private static TextBlock Cap(string text)
	{
		return new TextBlock
		{
			Text = text,
			Foreground = Ocean.Muted,
			VerticalAlignment = VerticalAlignment.Center,
			Margin = new Thickness(0.0, 0.0, 7.0, 0.0)
		};
	}

	private static UIElement Gap()
	{
		return new Border
		{
			Width = 1.0,
			Height = 20.0,
			Background = Ocean.BorderBr,
			Margin = new Thickness(8.0, 0.0, 14.0, 0.0)
		};
	}

	private UIElement BuildList()
	{
		Grid grid = new Grid();
		grid.RowDefinitions.Add(new RowDefinition
		{
			Height = new GridLength(1.0, GridUnitType.Star)
		});
		grid.RowDefinitions.Add(new RowDefinition
		{
			Height = GridLength.Auto
		});
		_list = new System.Windows.Controls.ListView
		{
			ItemsSource = _rows,
			SelectionMode = System.Windows.Controls.SelectionMode.Extended
		};
		GridView gridView = new GridView();
		gridView.Columns.Add(new GridViewColumn
		{
			Header = "",
			Width = 34.0,
			CellTemplate = CheckCell()
		});
		gridView.Columns.Add(Col("#", "No", 38.0));
		gridView.Columns.Add(Col("Số hiệu", "Number", 110.0));
		gridView.Columns.Add(Col("Tên bản vẽ", "Name", 330.0));
		gridView.Columns.Add(Col("Tỉ lệ", "ScaleText", 62.0));
		_list.View = gridView;
		Ocean.StyleView(_list);
		_view = CollectionViewSource.GetDefaultView(_rows);
		_view.Filter = delegate(object o)
		{
			string text = _find.Text;
			if (string.IsNullOrWhiteSpace(text))
			{
				return true;
			}
			if (!(o is ExportRow exportRow))
			{
				return false;
			}
			text = text.Trim();
			return (exportRow.Number ?? string.Empty).IndexOf(text, StringComparison.OrdinalIgnoreCase) >= 0 || (exportRow.Name ?? string.Empty).IndexOf(text, StringComparison.OrdinalIgnoreCase) >= 0;
		};
		Grid.SetRow(_list, 0);
		grid.Children.Add(_list);
		_count = new TextBlock
		{
			Foreground = Ocean.Sky,
			FontSize = 11.5,
			Margin = new Thickness(2.0, 7.0, 0.0, 0.0)
		};
		Grid.SetRow(_count, 1);
		grid.Children.Add(_count);
		return grid;
	}

	private static DataTemplate CheckCell()
	{
		FrameworkElementFactory frameworkElementFactory = new FrameworkElementFactory(typeof(System.Windows.Controls.CheckBox));
		frameworkElementFactory.SetBinding(ToggleButton_IsChecked, new System.Windows.Data.Binding("Sel")
		{
			Mode = BindingMode.TwoWay
		});
		frameworkElementFactory.SetValue(FrameworkElement.HorizontalAlignmentProperty, System.Windows.HorizontalAlignment.Center);
		frameworkElementFactory.SetValue(FrameworkElement.MarginProperty, new Thickness(0.0, 1.0, 0.0, 1.0));
		frameworkElementFactory.SetValue(System.Windows.Controls.Control.ForegroundProperty, Ocean.Text);
		return new DataTemplate
		{
			VisualTree = frameworkElementFactory
		};
	}

	private static GridViewColumn Col(string header, string path, double w)
	{
		return new GridViewColumn
		{
			Header = header,
			Width = w,
			DisplayMemberBinding = new System.Windows.Data.Binding(path)
		};
	}

	private System.Windows.Controls.Button Chip(string text, Action act)
	{
		System.Windows.Controls.Button button = Ocean.Btn(text);
		button.Height = 27.0;
		button.FontSize = 11.5;
		button.MinWidth = 0.0;
		button.Margin = new Thickness(0.0, 0.0, 6.0, 0.0);
		button.Padding = new Thickness(11.0, 0.0, 11.0, 0.0);
		button.Click += delegate
		{
			act();
		};
		return button;
	}

	private UIElement BuildPanes(string startFolder)
	{
		_paneCad = Wrap(CadPane());
		_panePdf = Wrap(PdfPane());
		Grid grid = new Grid();
		grid.Children.Add(_paneCad);
		grid.Children.Add(_panePdf);
		Grid grid2 = new Grid();
		grid2.RowDefinitions.Add(new RowDefinition
		{
			Height = new GridLength(1.0, GridUnitType.Star)
		});
		grid2.RowDefinitions.Add(new RowDefinition
		{
			Height = GridLength.Auto
		});
		Grid.SetRow(grid, 0);
		grid2.Children.Add(grid);
		Grid grid3 = new Grid
		{
			Margin = new Thickness(0.0, 7.0, 0.0, 0.0)
		};
		grid3.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = GridLength.Auto
		});
		grid3.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = new GridLength(1.0, GridUnitType.Star)
		});
		grid3.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = GridLength.Auto
		});
		TextBlock element = Cap("Thư mục xuất");
		Grid.SetColumn(element, 0);
		grid3.Children.Add(element);
		_folder = Theme.In(startFolder ?? string.Empty);
		Grid.SetColumn(_folder, 1);
		grid3.Children.Add(_folder);
		System.Windows.Controls.Button button = Chip("Chọn…", PickFolder);
		button.Margin = new Thickness(6.0, 0.0, 0.0, 0.0);
		Grid.SetColumn(button, 2);
		grid3.Children.Add(button);
		Grid.SetRow(grid3, 1);
		grid2.Children.Add(grid3);
		ShowPane(cad: true);
		return grid2;
	}

	private void ShowPane(bool cad)
	{
		if (_paneCad != null && _panePdf != null)
		{
			_paneCad.Visibility = ((!cad) ? Visibility.Collapsed : Visibility.Visible);
			_panePdf.Visibility = (cad ? Visibility.Collapsed : Visibility.Visible);
			SetTab(_btnCad, cad);
			SetTab(_btnPdf, !cad);
		}
	}

	private static UIElement Wrap(UIElement body)
	{
		return new ScrollViewer
		{
			Content = body,
			VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
			HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
			Background = System.Windows.Media.Brushes.Transparent,
			BorderThickness = new Thickness(0.0),
			Padding = new Thickness(0.0, 0.0, 8.0, 0.0)
		};
	}

	private UIElement CadPane()
	{
		StackPanel stackPanel = new StackPanel();
		StackPanel stackPanel2 = new StackPanel();
		_mode = Theme.Combo();
		_mode.Items.Add("Gộp vào MODEL của một file – xếp trái → phải");
		_mode.Items.Add("Gộp vào MỘT layout của một file – xếp trái → phải");
		_mode.Items.Add("Mỗi bản vẽ một layout – tab đánh số 1, 2, 3…");
		_mode.Items.Add("Mỗi bản vẽ một file DWG riêng – giữ nguyên tên");
		_mode.SelectedIndex = 0;
		_mode.SelectionChanged += delegate
		{
			SyncMode();
		};
		stackPanel2.Children.Add(_mode);
		_merged = Theme.In("PYKHANG_BanVe");
		_layoutName = Theme.In("Bản vẽ");
		_gap = Theme.In("500");
		_cols = Theme.In("0");
		_prefix = Theme.In(string.Empty);
		_suffix = Theme.In(string.Empty);
		stackPanel2.Children.Add(Field("Tên file gộp", _merged));
		stackPanel2.Children.Add(Field("Tên layout khi gộp", _layoutName));
		stackPanel2.Children.Add(Field("Khe hở giữa hai khung (mm)", _gap));
		stackPanel2.Children.Add(Field("Số bản vẽ mỗi hàng (0 = một hàng)", _cols));
		stackPanel2.Children.Add(Field("Tiền tố tên file", _prefix));
		stackPanel2.Children.Add(Field("Hậu tố tên file", _suffix));
		_trim = Check("Cắt bỏ mọi nét nằm ngoài khung tên", on: true);
		stackPanel2.Children.Add(_trim);
		_border = Check("Nét bao view — bật Crop Region để chính Revit vẽ", on: true);
		stackPanel2.Children.Add(_border);
		_wrap = Check("Bọc cả bản vẽ vào một block", on: false);
		stackPanel2.Children.Add(_wrap);
		stackPanel2.Children.Add(Theme.Hint("Xuất theo Sheet thì khung tên đi kèm bản vẽ, và khe hở được đo từ mép khung tên — không bản vẽ nào đè lên bản vẽ bên cạnh. Nét vượt ra ngoài khung bị cắt tại đúng mép: trong AutoCAD viewport tự che phần thò ra, còn bản gộp thì không ai che, một đường lưới kéo dài là đủ đẩy bản vẽ bên cạnh ra xa hàng chục mét."));
		stackPanel2.Children.Add(Theme.Hint("Nét bao view: add-in bật \"Crop Region Visible\" cho từng view ngay trước khi xuất rồi hoàn tác — nét bao vì thế là nét mặc định của chính Revit, không phải một đường add-in tự vẽ. View chưa bật vùng cắt thì không có gì để vẽ; báo cáo cuối đếm số view đó."));
		stackPanel.Children.Add(Ocean.Group("Cách xếp bản vẽ", stackPanel2));
		StackPanel stackPanel3 = new StackPanel();
		_trueColor = Check("Giữ đúng màu RGB như thiết lập trong view (True Color)", on: true);
		_byEntity = Check("Ghi màu và độ đậm nhạt lên từng đối tượng (ByEntity)", on: true);
		_mergeLines = Check("Gộp nét trùng nhau — chống vỡ nét khi in", on: true);
		stackPanel3.Children.Add(_trueColor);
		stackPanel3.Children.Add(_byEntity);
		stackPanel3.Children.Add(_mergeLines);
		stackPanel3.Children.Add(Theme.Hint("Tắt hai mục đầu là quay về cách cũ: màu theo bảng chỉ số và theo layer, hợp với quy trình dùng file CTB có sẵn."));
		_dwgVer = Theme.Combo();
		string[] array = new string[3] { "2018", "2013", "2010" };
		foreach (string newItem in array)
		{
			_dwgVer.Items.Add(newItem);
		}
		_dwgVer.SelectedItem = "2013";
		stackPanel3.Children.Add(Field("Phiên bản file DWG", _dwgVer));
		stackPanel.Children.Add(Ocean.Group("Màu & nét", stackPanel3));
		StackPanel stackPanel4 = new StackPanel();
		_cadLink = LinkCombo();
		_rvtLink = LinkCombo();
		_cadColor = ColorBtn(() => _cadRgb, delegate(int v)
		{
			_cadRgb = v;
		});
		_rvtColor = ColorBtn(() => _rvtRgb, delegate(int v)
		{
			_rvtRgb = v;
		});
		stackPanel4.Children.Add(LinkRow("Link CAD", _cadLink, _cadColor));
		stackPanel4.Children.Add(LinkRow("Link Revit", _rvtLink, _rvtColor));
		stackPanel4.Children.Add(Theme.Hint("Đổi màu nền chỉ áp dụng cho lần xuất này. Model của anh không bị động đến — add-in hoàn tác toàn bộ ngay sau khi ghi file xong."));
		stackPanel.Children.Add(Ocean.Group("Màu nền của file link", stackPanel4));
		StackPanel stackPanel5 = new StackPanel();
		_explode = Check("Phá block, chỉ giữ lại block khung tên", on: true);
		_explode.Checked += delegate
		{
			SyncMode();
		};
		_explode.Unchecked += delegate
		{
			SyncMode();
		};
		stackPanel5.Children.Add(_explode);
		stackPanel5.Children.Add(Theme.Hint("Revit bó mọi family thành block khi xuất. Bản vẽ giao đi là để sửa, mà mọi thứ nằm trong block thì mỗi lần sửa đều phải chui vào rồi thoát ra. Bật mục này thì add-in phá hết thành nét rời — trừ khung tên: khung tên không ai sửa lẻ một nét, nhưng lại hay phải thay cả cái, để nguyên block là đúng."));
		_keepBg = Check("Giữ nguyên block của nền kiến trúc, kết cấu và link CAD", on: false);
		stackPanel5.Children.Add(_keepBg);
		stackPanel5.Children.Add(Theme.Hint("Đường lui khi file phồng quá mức. Một block chèn trăm lần chỉ lưu hình học MỘT bản, phá cả trăm lần là nhân hình học lên trăm — bản thử nghiệm tháng 8 làm file từ 640 KB lên 9,5 MB. Nền kiến trúc và link CAD là phần chiếm hình học lớn nhất và cũng là phần không ai sửa, nên chừa lại chúng là giữ được phần lớn dung lượng."));
		stackPanel.Children.Add(Ocean.Group("Phá block", stackPanel5));
		StackPanel stackPanel6 = new StackPanel();
		_engine = Theme.Combo();
		_engine.Items.Add("Tự động – có AutoCAD thì dùng thêm để kiểm tra file");
		_engine.Items.Add("Bắt buộc dùng AutoCAD");
		_engine.Items.Add("Chỉ dùng bộ xử lý nội bộ");
		_engine.SelectedIndex = 2;
		stackPanel6.Children.Add(_engine);
		_audit = Check("Cho AutoCAD chạy AUDIT + PURGE trước khi lưu (chậm)", on: false);
		stackPanel6.Children.Add(_audit);
		stackPanel6.Children.Add(Theme.Hint("Mỗi file là một lần khởi động lõi AutoCAD, mất vài chục giây — xuất file rời thì nhân lên bằng số bản vẽ. Đây là bước bảo chứng, không phải bước dựng hình: bật khi cần giao file ra ngoài, còn làm việc hằng ngày thì không đáng đợi."));
		bool available = AcadConsole.Available;
		stackPanel6.Children.Add(new TextBlock
		{
			Text = (available ? "Đã tìm thấy AutoCAD trên máy này." : "Không thấy AutoCAD — add-in tự xử lý toàn bộ."),
			Foreground = (available ? Ocean.Sky : Ocean.Muted),
			FontSize = 11.5,
			Margin = new Thickness(0.0, 4.0, 0.0, 0.0)
		});
		stackPanel.Children.Add(Ocean.Group("Bộ xử lý", stackPanel6));
		SyncMode();
		return stackPanel;
	}

	private System.Windows.Controls.ComboBox LinkCombo()
	{
		System.Windows.Controls.ComboBox comboBox = Theme.Combo();
		comboBox.Items.Add("Giữ nguyên như trong Revit");
		comboBox.Items.Add("Ép về một màu");
		comboBox.Items.Add("Ép về một màu + làm mờ");
		comboBox.Items.Add("Ẩn hẳn khỏi bản vẽ");
		comboBox.SelectedIndex = 0;
		comboBox.SelectionChanged += delegate
		{
			SyncMode();
		};
		return comboBox;
	}

	private System.Windows.Controls.Button ColorBtn(Func<int> get, Action<int> set)
	{
		System.Windows.Controls.Button b = Ocean.Btn("     ");
		b.Height = 28.0;
		b.MinWidth = 54.0;
		b.Margin = new Thickness(8.0, 0.0, 0.0, 0.0);
		Paint(b, get());
		b.Click += delegate
		{
			int num = get();
			using ColorDialog colorDialog = new ColorDialog();
			colorDialog.FullOpen = true;
			colorDialog.Color = System.Drawing.Color.FromArgb((num >> 16) & 0xFF, (num >> 8) & 0xFF, num & 0xFF);
			if (colorDialog.ShowDialog() == System.Windows.Forms.DialogResult.OK)
			{
				int num2 = (colorDialog.Color.R << 16) | (colorDialog.Color.G << 8) | colorDialog.Color.B;
				set(num2);
				Paint(b, num2);
			}
		};
		return b;
	}

	private static void Paint(System.Windows.Controls.Button b, int rgb)
	{
		SolidColorBrush solidColorBrush = new SolidColorBrush(System.Windows.Media.Color.FromRgb((byte)((rgb >> 16) & 0xFF), (byte)((rgb >> 8) & 0xFF), (byte)(rgb & 0xFF)));
		((Freezable)solidColorBrush).Freeze();
		b.Background = solidColorBrush;
	}

	private static UIElement LinkRow(string label, System.Windows.Controls.ComboBox combo, System.Windows.Controls.Button color)
	{
		Grid grid = new Grid
		{
			Margin = new Thickness(0.0, 0.0, 0.0, 6.0)
		};
		grid.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = new GridLength(92.0)
		});
		grid.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = new GridLength(1.0, GridUnitType.Star)
		});
		grid.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = GridLength.Auto
		});
		TextBlock element = Cap(label);
		Grid.SetColumn(element, 0);
		grid.Children.Add(element);
		combo.Margin = new Thickness(0.0);
		Grid.SetColumn(combo, 1);
		grid.Children.Add(combo);
		Grid.SetColumn(color, 2);
		grid.Children.Add(color);
		return grid;
	}

	private UIElement PdfPane()
	{
		StackPanel stackPanel = new StackPanel();
		if (!RevitPdfExport.Supported)
		{
			stackPanel.Children.Add(new TextBlock
			{
				Text = "Bản Revit đang chạy chưa có API xuất PDF (cần Revit 2022 trở lên).",
				Foreground = Ocean.Danger,
				TextWrapping = TextWrapping.Wrap,
				Margin = new Thickness(0.0, 0.0, 0.0, 8.0)
			});
		}
		StackPanel stackPanel2 = new StackPanel();
		_pdfCombine = Check("Gộp tất cả thành một file PDF nhiều trang", on: false);
		_pdfCombine.Checked += delegate
		{
			SyncMode();
		};
		_pdfCombine.Unchecked += delegate
		{
			SyncMode();
		};
		stackPanel2.Children.Add(_pdfCombine);
		_pdfName = Theme.In("PYKHANG_BanVe");
		_pdfPrefix = Theme.In(string.Empty);
		_pdfSuffix = Theme.In(string.Empty);
		stackPanel2.Children.Add(Field("Tên file PDF gộp", _pdfName));
		stackPanel2.Children.Add(Field("Tiền tố tên file", _pdfPrefix));
		stackPanel2.Children.Add(Field("Hậu tố tên file", _pdfSuffix));
		stackPanel.Children.Add(Ocean.Group("File ra", stackPanel2));
		StackPanel stackPanel3 = new StackPanel();
		_pdfPaper = Theme.Combo();
		string[] array = new string[6] { "Theo khổ của sheet", "A0", "A1", "A2", "A3", "A4" };
		foreach (string newItem in array)
		{
			_pdfPaper.Items.Add(newItem);
		}
		_pdfPaper.SelectedIndex = 0;
		stackPanel3.Children.Add(Field("Khổ giấy", _pdfPaper));
		_pdfOrient = Theme.Combo();
		_pdfOrient.Items.Add("Để Revit tự chọn");
		_pdfOrient.Items.Add("Nằm ngang");
		_pdfOrient.Items.Add("Dựng đứng");
		_pdfOrient.SelectedIndex = 0;
		stackPanel3.Children.Add(Field("Hướng giấy", _pdfOrient));
		stackPanel3.Children.Add(Theme.Hint("Bản vẽ luôn in ở 100%, không co giãn cho vừa giấy — co giãn là tỉ lệ ghi trên khung tên không còn đúng với bản in. Khổ lệch thì đổi khổ, đừng thu hình."));
		stackPanel.Children.Add(Ocean.Group("Khổ giấy", stackPanel3));
		StackPanel stackPanel4 = new StackPanel();
		_pdfInk = Theme.Combo();
		_pdfInk.Items.Add("In màu");
		_pdfInk.Items.Add("Thang xám");
		_pdfInk.Items.Add("Đen trắng — mọi nét về đen tuyền");
		_pdfInk.SelectedIndex = 0;
		stackPanel4.Children.Add(Field("Mực in", _pdfInk));
		_pdfRaster = Theme.Combo();
		_pdfRaster.Items.Add("Cao nhất (Presentation)");
		_pdfRaster.Items.Add("Cao (High)");
		_pdfRaster.Items.Add("Trung bình (Medium)");
		_pdfRaster.Items.Add("Thấp (Low)");
		_pdfRaster.SelectedIndex = 0;
		stackPanel4.Children.Add(Field("Chất lượng ảnh", _pdfRaster));
		_pdfDpi = Theme.Combo();
		string[] array2 = new string[4] { "1200", "600", "300", "72" };
		foreach (string newItem2 in array2)
		{
			_pdfDpi.Items.Add(newItem2);
		}
		_pdfDpi.SelectedItem = "1200";
		stackPanel4.Children.Add(Field("Độ phân giải (dpi)", _pdfDpi));
		stackPanel4.Children.Add(Theme.Hint("Nét và chữ được xuất dạng vector — phóng to bao nhiêu vẫn sắc, giữ đúng màu và bề dày như trên sheet. Hai ô dưới chỉ chi phối phần Revit buộc phải chuyển thành ảnh: view có đổ bóng, độ trong suốt, nét vẽ tay (Sketchy Lines) hoặc kiểu hiển thị Realistic. Nếu PDF ra mờ và bệt màu, gần như chắc chắn view đó đang bật một trong bốn thứ vừa kể — tắt trong sheet là hết mờ."));
		stackPanel.Children.Add(Ocean.Group("Chất lượng", stackPanel4));
		StackPanel stackPanel5 = new StackPanel();
		_pdfCrop = Check("Ẩn khung cắt (crop boundary)", on: true);
		_pdfScope = Check("Ẩn Scope Box", on: true);
		_pdfRef = Check("Ẩn Reference Plane", on: true);
		_pdfTags = Check("Ẩn ký hiệu view chưa đặt lên sheet", on: true);
		_pdfMask = Check("Che nét trùng nhau", on: true);
		stackPanel5.Children.Add(_pdfCrop);
		stackPanel5.Children.Add(_pdfScope);
		stackPanel5.Children.Add(_pdfRef);
		stackPanel5.Children.Add(_pdfTags);
		stackPanel5.Children.Add(_pdfMask);
		stackPanel.Children.Add(Ocean.Group("Dọn bản vẽ trước khi in", stackPanel5));
		return stackPanel;
	}

	private static System.Windows.Controls.CheckBox Check(string text, bool on)
	{
		System.Windows.Controls.CheckBox checkBox = new System.Windows.Controls.CheckBox
		{
			Content = text,
			IsChecked = on,
			Margin = new Thickness(0.0, 2.0, 0.0, 4.0)
		};
		Ocean.StyleCheck(checkBox);
		return checkBox;
	}

	private static UIElement Field(string label, FrameworkElement input)
	{
		Grid grid = new Grid
		{
			Margin = new Thickness(0.0, 0.0, 0.0, 6.0)
		};
		grid.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = new GridLength(178.0)
		});
		grid.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = new GridLength(1.0, GridUnitType.Star)
		});
		TextBlock element = new TextBlock
		{
			Text = label,
			Foreground = Ocean.Muted,
			VerticalAlignment = VerticalAlignment.Center,
			TextWrapping = TextWrapping.Wrap,
			Margin = new Thickness(0.0, 0.0, 8.0, 0.0)
		};
		Grid.SetColumn(element, 0);
		grid.Children.Add(element);
		input.Width = double.NaN;
		input.HorizontalAlignment = System.Windows.HorizontalAlignment.Stretch;
		input.Margin = new Thickness(0.0);
		Grid.SetColumn(input, 1);
		grid.Children.Add(input);
		return grid;
	}

	private void Fill(int mode)
	{
		_rows.Clear();
		if (mode == 2)
		{
			if (_current != null)
			{
				_rows.Add(new ExportRow
				{
					Item = _current,
					Sel = true
				});
			}
			Renumber();
			if (_setBox != null)
			{
				_quiet = true;
				_setBox.SelectedIndex = 0;
				_quiet = false;
				_setBox.IsEnabled = false;
			}
			if (_find != null)
			{
				_find.IsEnabled = false;
			}
			UpdateCount();
			return;
		}
		if (_setBox != null)
		{
			_setBox.IsEnabled = _sets.Count > 0;
		}
		if (_find != null)
		{
			_find.IsEnabled = true;
		}
		foreach (ExportItem item in (mode == 0) ? _sheets : _views)
		{
			_rows.Add(new ExportRow
			{
				Item = item,
				Sel = true
			});
		}
		Renumber();
		if (_setBox != null && _setBox.SelectedIndex > 0)
		{
			ApplySet();
		}
		UpdateCount();
	}

	private void ApplySet()
	{
		if (_quiet || _setBox == null)
		{
			return;
		}
		int selectedIndex = _setBox.SelectedIndex;
		if (selectedIndex <= 0 || selectedIndex - 1 >= _sets.Count)
		{
			SetAllRows(on: true);
			UpdateCount();
			return;
		}
		ExportCollector.SheetSetInfo sheetSetInfo = _sets[selectedIndex - 1];
		int num = 0;
		foreach (ExportRow row in _rows)
		{
			if (row.Sel = row.Item != null && sheetSetInfo.Ids.Contains(ExportCollector.IdOf(row.Item.Id)))
			{
				num++;
			}
		}
		if (num == 0)
		{
			_status.Text = "Bộ \"" + sheetSetInfo.Name + "\" không có bản vẽ nào trong danh sách đang hiển thị — thử chuyển giữa Sheet và View.";
			_status.Foreground = Ocean.Danger;
		}
		else
		{
			_status.Text = "Đã chọn " + num + " bản vẽ theo bộ \"" + sheetSetInfo.Name + "\".";
			_status.Foreground = Ocean.Sky;
		}
		UpdateCount();
	}

	private void SetAllRows(bool on)
	{
		foreach (ExportRow row in _rows)
		{
			row.Sel = on;
		}
	}

	private void Renumber()
	{
		for (int i = 0; i < _rows.Count; i++)
		{
			_rows[i].No = i + 1;
			_rows[i].Item.Order = i;
		}
	}

	private void UpdateCount()
	{
		int num = _rows.Count((ExportRow r) => r.Sel);
		_count.Text = "Đã chọn " + num + " / " + _rows.Count + " bản vẽ";
	}

	private void SetAll(bool on)
	{
		ClearSet();
		foreach (ExportRow item in Visible())
		{
			item.Sel = on;
		}
		UpdateCount();
	}

	private void Invert()
	{
		ClearSet();
		foreach (ExportRow item in Visible())
		{
			item.Sel = !item.Sel;
		}
		UpdateCount();
	}

	private void ClearSet()
	{
		if (_setBox != null && _setBox.SelectedIndex != 0)
		{
			_quiet = true;
			_setBox.SelectedIndex = 0;
			_quiet = false;
		}
	}

	private IEnumerable<ExportRow> Visible()
	{
		if (_view == null)
		{
			return _rows;
		}
		return ((IEnumerable)_view).Cast<ExportRow>().ToList();
	}

	private void Move(int delta)
	{
		List<ExportRow> list = _list.SelectedItems.Cast<ExportRow>().ToList();
		if (list.Count == 0)
		{
			return;
		}
		List<ExportRow> list2 = ((delta < 0) ? list.OrderBy((ExportRow r) => _rows.IndexOf(r)).ToList() : list.OrderByDescending((ExportRow r) => _rows.IndexOf(r)).ToList());
		foreach (ExportRow item in list2)
		{
			int num = _rows.IndexOf(item);
			int num2 = num + delta;
			if (num2 >= 0 && num2 < _rows.Count)
			{
				_rows.Move(num, num2);
			}
		}
		Renumber();
		_list.SelectedItems.Clear();
		foreach (ExportRow item2 in list)
		{
			_list.SelectedItems.Add(item2);
		}
	}

	private void SortByNumber()
	{
		ExportCollector.NaturalOrder comparer = new ExportCollector.NaturalOrder();
		List<ExportRow> list = _rows.OrderBy((ExportRow r) => string.IsNullOrEmpty(r.Number) ? r.Name : r.Number, comparer).ToList();
		_rows.Clear();
		foreach (ExportRow item in list)
		{
			_rows.Add(item);
		}
		Renumber();
	}

	private void PickFolder()
	{
		using FolderBrowserDialog folderBrowserDialog = new FolderBrowserDialog();
		folderBrowserDialog.Description = "Chọn thư mục lưu bản vẽ xuất ra";
		folderBrowserDialog.ShowNewFolderButton = true;
		if (!string.IsNullOrWhiteSpace(_folder.Text) && Directory.Exists(_folder.Text))
		{
			folderBrowserDialog.SelectedPath = _folder.Text;
		}
		if (folderBrowserDialog.ShowDialog() == System.Windows.Forms.DialogResult.OK)
		{
			_folder.Text = folderBrowserDialog.SelectedPath;
		}
	}

	private void SyncMode()
	{
		if (_mode != null)
		{
			bool isEnabled = _mode.SelectedIndex != 3;
			bool isEnabled2 = _mode.SelectedIndex == 1;
			bool isEnabled3 = _mode.SelectedIndex == 0 || _mode.SelectedIndex == 1;
			_merged.IsEnabled = isEnabled;
			_layoutName.IsEnabled = isEnabled2;
			_gap.IsEnabled = isEnabled3;
			_cols.IsEnabled = isEnabled3;
			if (_keepBg != null && _explode != null)
			{
				_keepBg.IsEnabled = _explode.IsChecked == true;
			}
			if (_cadColor != null && _cadLink != null)
			{
				_cadColor.IsEnabled = _cadLink.SelectedIndex == 1 || _cadLink.SelectedIndex == 2;
			}
			if (_rvtColor != null && _rvtLink != null)
			{
				_rvtColor.IsEnabled = _rvtLink.SelectedIndex == 1 || _rvtLink.SelectedIndex == 2;
			}
			if (_pdfName != null && _pdfCombine != null)
			{
				_pdfName.IsEnabled = _pdfCombine.IsChecked == true;
			}
		}
	}

	private void Go(string what)
	{
		if (what == "cad" && (!double.TryParse(_gap.Text, out double gap) || double.IsNaN(gap) || double.IsInfinity(gap) || gap < 0))
		{
			Warn("Khe hở phải là số không âm."); return;
		}
		if (what == "cad" && (!int.TryParse(_cols.Text, out int cols) || cols < 0))
		{
			Warn("Số bản vẽ mỗi hàng phải là số nguyên không âm."); return;
		}
		VieExportOptions vieExportOptions = Harvest();
		string text = vieExportOptions.Validate();
		if (text != null)
		{
			Warn(text);
			return;
		}
		if (what == "pdf" && !RevitPdfExport.Supported)
		{
			Warn("Bản Revit này chưa có API xuất PDF. Cần Revit 2022 trở lên.");
			return;
		}
		Choice = what;
		Options = vieExportOptions;
		base.DialogResult = true;
		Close();
	}

	private void Warn(string msg)
	{
		_status.Text = msg.Replace('\n', ' ');
		_status.Foreground = Ocean.Danger;
	}

	private VieExportOptions Harvest()
	{
		VieExportOptions vieExportOptions = new VieExportOptions();
		vieExportOptions.OutputFolder = (_folder.Text ?? string.Empty).Trim();
		vieExportOptions.Items = (from r in _rows
			where r.Sel
			select r.Item).ToList();
		for (int num = 0; num < vieExportOptions.Items.Count; num++)
		{
			vieExportOptions.Items[num].Order = num;
		}
		vieExportOptions.Mode = (CadLayoutMode)Math.Max(0, _mode.SelectedIndex);
		vieExportOptions.MergedFileName = _merged.Text;
		vieExportOptions.SingleLayoutName = _layoutName.Text;
		vieExportOptions.Prefix = _prefix.Text ?? string.Empty;
		vieExportOptions.Suffix = _suffix.Text ?? string.Empty;
		vieExportOptions.GapMm = Num(_gap.Text, 500.0);
		vieExportOptions.ColumnsPerRow = (int)Num(_cols.Text, 0.0);
		vieExportOptions.TrueColor = _trueColor.IsChecked == true;
		vieExportOptions.PropertiesByEntity = _byEntity.IsChecked == true;
		vieExportOptions.MergeCoincidentLines = _mergeLines.IsChecked == true;
		vieExportOptions.TrimOutsideFrame = _trim.IsChecked == true;
		vieExportOptions.ShowCropBorder = _border.IsChecked == true;
		vieExportOptions.WrapSheetInBlock = _wrap.IsChecked == true;
		vieExportOptions.DwgVersion = (_dwgVer.SelectedItem as string) ?? "2013";
		vieExportOptions.CadLink = (LinkColorMode)Math.Max(0, _cadLink.SelectedIndex);
		vieExportOptions.CadLinkRgb = _cadRgb;
		vieExportOptions.RevitLink = (LinkColorMode)Math.Max(0, _rvtLink.SelectedIndex);
		vieExportOptions.RevitLinkRgb = _rvtRgb;
		vieExportOptions.ExplodeBlocks = _explode.IsChecked == true;
		vieExportOptions.KeepBackgroundBlocks = _keepBg.IsChecked == true;
		vieExportOptions.Engine = (DwgEngine)Math.Max(0, _engine.SelectedIndex);
		vieExportOptions.AcadAudit = _audit.IsChecked == true;
		vieExportOptions.PdfCombine = _pdfCombine.IsChecked == true;
		vieExportOptions.PdfCombinedName = _pdfName.Text;
		vieExportOptions.PdfInk = Math.Max(0, _pdfInk.SelectedIndex);
		vieExportOptions.PdfRaster = Math.Max(0, _pdfRaster.SelectedIndex);
		vieExportOptions.PdfDpi = (int)Num(_pdfDpi.SelectedItem as string, 1200.0);
		vieExportOptions.PdfPaper = ((_pdfPaper.SelectedIndex <= 0) ? string.Empty : ((_pdfPaper.SelectedItem as string) ?? string.Empty));
		vieExportOptions.PdfOrient = Math.Max(0, _pdfOrient.SelectedIndex);
		vieExportOptions.PdfHideCropBoundaries = _pdfCrop.IsChecked == true;
		vieExportOptions.PdfHideScopeBoxes = _pdfScope.IsChecked == true;
		vieExportOptions.PdfHideRefPlanes = _pdfRef.IsChecked == true;
		vieExportOptions.PdfHideUnrefTags = _pdfTags.IsChecked == true;
		vieExportOptions.PdfMaskCoincidentLines = _pdfMask.IsChecked == true;
		vieExportOptions.PdfPrefix = _pdfPrefix.Text ?? string.Empty;
		vieExportOptions.PdfSuffix = _pdfSuffix.Text ?? string.Empty;
		return vieExportOptions;
	}

	private static double Num(string s, double def)
	{
		if (double.TryParse((s ?? string.Empty).Trim(), out var result))
		{
			return result;
		}
		return def;
	}
}
