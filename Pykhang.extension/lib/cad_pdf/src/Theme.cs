using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Effects;

namespace Pykhang.CadPdf.UI;

internal static class Theme
{
	public static readonly Brush InkLine = Freeze(Color.FromRgb(62, 82, 102));

	public static readonly Brush GhostLine = Freeze(Color.FromRgb(175, 188, 201));

	public static readonly Brush Accent2 = Freeze(Color.FromRgb(74, 144, 206));

	private static readonly Brush PaperInk = Freeze(Color.FromRgb(51, 84, 111));

	public static Brush WindowBg => Ocean.PanelBg();

	public static Brush CardBg => Ocean.CardFace;

	public static Brush Primary => Ocean.Primary;

	public static Brush PrimaryDk => Ocean.Pale;

	public static Brush BorderBr => Ocean.BorderBr;

	public static Brush TextBr => Ocean.Text;

	public static Brush SubTextBr => Ocean.Muted;

	public static Brush DangerBr => Ocean.Danger;

	public static Brush LogoBlue => Ocean.Sky;

	private static Brush Freeze(Color c)
	{
		SolidColorBrush solidColorBrush = new SolidColorBrush(c);
		((Freezable)solidColorBrush).Freeze();
		return solidColorBrush;
	}

	public static Grid Raised(UIElement child, double corner = 12.0, double depth = 4.0, double blur = 10.0, Thickness? pad = null)
	{
		Grid grid = new Grid();
		Border border = Ocean.Card(child, pad ?? new Thickness(14.0));
		border.CornerRadius = new CornerRadius((corner > 14.0) ? corner : 14.0);
		border.Margin = new Thickness(0.0);
		grid.Children.Add(border);
		return grid;
	}

	public static Border Inset(UIElement child, double corner = 10.0, Thickness? pad = null)
	{
		//IL_0019: Unknown result type (might be due to invalid IL or missing references)
		//IL_0037: Unknown result type (might be due to invalid IL or missing references)
		LinearGradientBrush linearGradientBrush = new LinearGradientBrush
		{
			StartPoint = new Point(0.0, 0.0),
			EndPoint = new Point(0.0, 1.0),
			GradientStops = 
			{
				new GradientStop(Skin.Deep(Skin.Bg, 0.62), 0.0),
				new GradientStop(Skin.Deep(Skin.Bg, 0.34), 1.0)
			}
		};
		((Freezable)linearGradientBrush).Freeze();
		return new Border
		{
			Background = linearGradientBrush,
			BorderBrush = Ocean.BorderBr,
			BorderThickness = new Thickness(1.0),
			CornerRadius = new CornerRadius(corner),
			Padding = (pad ?? new Thickness(12.0)),
			Child = child
		};
	}

	public static Window NewWindow(string title, double width, double height)
	{
		return new Window
		{
			Title = title,
			Width = width,
			Height = height,
			WindowStartupLocation = WindowStartupLocation.CenterScreen,
			Background = WindowBg,
			FontFamily = Ocean.Font,
			FontSize = 13.0,
			ResizeMode = ResizeMode.CanResize,
			ShowInTaskbar = false
		};
	}

	public static TextBlock Slogan()
	{
		return new TextBlock
		{
			Text = "Nhanh hơn, hiệu quả hơn!",
			FontSize = 22.0,
			FontStyle = FontStyles.Italic,
			FontWeight = FontWeights.Medium,
			Foreground = Ocean.Pale,
			Opacity = 0.9,
			VerticalAlignment = VerticalAlignment.Bottom,
			Margin = new Thickness(12.0, 0.0, 0.0, 2.0)
		};
	}

	public static UIElement Header(string text)
	{
		Grid grid = new Grid();
		grid.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = GridLength.Auto
		});
		grid.ColumnDefinitions.Add(new ColumnDefinition
		{
			Width = new GridLength(1.0, GridUnitType.Star)
		});
		TextBlock element = new TextBlock
		{
			Text = text,
			FontSize = 16.0,
			FontWeight = FontWeights.Bold,
			Foreground = TextBr,
			VerticalAlignment = VerticalAlignment.Bottom
		};
		Grid.SetColumn(element, 0);
		grid.Children.Add(element);
		Viewbox element2 = new Viewbox
		{
			Child = Slogan(),
			Stretch = Stretch.Uniform,
			StretchDirection = StretchDirection.DownOnly,
			HorizontalAlignment = HorizontalAlignment.Right,
			VerticalAlignment = VerticalAlignment.Bottom
		};
		Grid.SetColumn(element2, 1);
		grid.Children.Add(element2);
		StackPanel stackPanel = new StackPanel
		{
			Margin = new Thickness(0.0, 0.0, 0.0, 9.0)
		};
		stackPanel.Children.Add(grid);
		stackPanel.Children.Add(new Border
		{
			Height = 1.0,
			Background = Ocean.CardBorder,
			Margin = new Thickness(0.0, 7.0, 0.0, 0.0)
		});
		return stackPanel;
	}

	public static UIElement Section(string text)
	{
		return Ocean.Sect(text);
	}

	public static TextBox In(string text = "", double width = double.NaN)
	{
		TextBox textBox = new TextBox
		{
			Text = text,
			Padding = new Thickness(7.0, 4.0, 7.0, 4.0),
			Foreground = Ocean.InputFg,
			CaretBrush = Ocean.Ice,
			SelectionBrush = Ocean.Light,
			BorderThickness = new Thickness(1.0),
			BorderBrush = Ocean.InputBorder,
			Background = Ocean.InputBg,
			VerticalContentAlignment = VerticalAlignment.Center
		};
		if (!double.IsNaN(width))
		{
			textBox.Width = width;
		}
		return textBox;
	}

	public static ComboBox Combo(double width = double.NaN)
	{
		ComboBox comboBox = new ComboBox
		{
			MinHeight = 28.0,
			Margin = new Thickness(0.0, 0.0, 0.0, 7.0)
		};
		Ocean.StyleCombo(comboBox);
		if (!double.IsNaN(width))
		{
			comboBox.Width = width;
		}
		return comboBox;
	}

	public static TextBlock Lbl(string text)
	{
		return new TextBlock
		{
			Text = text,
			Foreground = TextBr,
			TextWrapping = TextWrapping.Wrap,
			Margin = new Thickness(0.0, 0.0, 0.0, 3.0)
		};
	}

	public static TextBlock Hint(string text)
	{
		return Ocean.Note(Sub(text));
	}

	public static TextBlock Sub(string text)
	{
		return new TextBlock
		{
			Text = text,
			Foreground = SubTextBr,
			FontSize = 11.0,
			TextWrapping = TextWrapping.Wrap,
			LineHeight = 15.0,
			Margin = new Thickness(0.0, 1.0, 0.0, 4.0)
		};
	}

	public static Button Btn(string text, bool primary)
	{
		Button button = (primary ? Ocean.Cta(text) : Ocean.Btn(text));
		button.MinWidth = 96.0;
		button.Height = 32.0;
		button.FontSize = 12.5;
		button.Margin = new Thickness(7.0, 0.0, 0.0, 0.0);
		return button;
	}

	public static void StyleTabs(TabControl tabs)
	{
		FrameworkElementFactory frameworkElementFactory = new FrameworkElementFactory(typeof(Border));
		frameworkElementFactory.Name = "face";
		frameworkElementFactory.SetValue(Border.CornerRadiusProperty, new CornerRadius(10.0));
		frameworkElementFactory.SetValue(Border.BackgroundProperty, Ocean.ChipBg);
		frameworkElementFactory.SetValue(Border.BorderBrushProperty, Ocean.BorderBr);
		frameworkElementFactory.SetValue(Border.BorderThicknessProperty, new Thickness(1.0));
		frameworkElementFactory.SetValue(Border.PaddingProperty, new Thickness(16.0, 7.0, 16.0, 7.0));
		frameworkElementFactory.SetValue(FrameworkElement.MarginProperty, new Thickness(0.0, 0.0, 8.0, 6.0));
		FrameworkElementFactory frameworkElementFactory2 = new FrameworkElementFactory(typeof(ContentPresenter));
		frameworkElementFactory2.SetValue(ContentPresenter.ContentSourceProperty, "Header");
		frameworkElementFactory2.SetValue(FrameworkElement.HorizontalAlignmentProperty, HorizontalAlignment.Center);
		frameworkElementFactory2.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
		frameworkElementFactory.AppendChild(frameworkElementFactory2);
		ControlTemplate controlTemplate = new ControlTemplate(typeof(TabItem))
		{
			VisualTree = frameworkElementFactory
		};
		Trigger trigger = new Trigger
		{
			Property = UIElement.IsMouseOverProperty,
			Value = true
		};
		trigger.Setters.Add(new Setter(Border.BorderBrushProperty, Ocean.Light, "face"));
		controlTemplate.Triggers.Add(trigger);
		Trigger trigger2 = new Trigger
		{
			Property = TabItem.IsSelectedProperty,
			Value = true
		};
		trigger2.Setters.Add(new Setter(Border.BackgroundProperty, Ocean.SelBg, "face"));
		trigger2.Setters.Add(new Setter(Border.BorderBrushProperty, Ocean.Sky, "face"));
		trigger2.Setters.Add(new Setter(Control.ForegroundProperty, Brushes.White));
		trigger2.Setters.Add(new Setter(UIElement.EffectProperty, new DropShadowEffect
		{
			Color = Ocean.CLight,
			BlurRadius = 16.0,
			ShadowDepth = 0.0,
			Opacity = 0.4
		}, "face"));
		controlTemplate.Triggers.Add(trigger2);
		Style style = new Style(typeof(TabItem));
		style.Setters.Add(new Setter(Control.TemplateProperty, controlTemplate));
		style.Setters.Add(new Setter(Control.ForegroundProperty, Ocean.Muted));
		style.Setters.Add(new Setter(Control.FontWeightProperty, FontWeights.SemiBold));
		style.Setters.Add(new Setter(FrameworkElement.CursorProperty, Cursors.Hand));
		tabs.ItemContainerStyle = style;
		tabs.Background = Brushes.Transparent;
		tabs.BorderThickness = new Thickness(0.0);
	}

	public static Border Card(UIElement child)
	{
		Border border = Ocean.Card(child, new Thickness(12.0, 10.0, 12.0, 10.0));
		border.Margin = new Thickness(0.0, 0.0, 0.0, 9.0);
		return border;
	}

	public static StackPanel ButtonRow(params Button[] buttons)
	{
		StackPanel stackPanel = new StackPanel
		{
			Orientation = Orientation.Horizontal,
			HorizontalAlignment = HorizontalAlignment.Right,
			Margin = new Thickness(0.0, 5.0, 2.0, 2.0)
		};
		foreach (Button element in buttons)
		{
			stackPanel.Children.Add(element);
		}
		return stackPanel;
	}

	public static Border Paper(UIElement child, double corner = 8.0, Thickness? pad = null)
	{
		return new Border
		{
			Background = Freeze(Color.FromRgb(247, 251, 254)),
			BorderThickness = new Thickness(0.0),
			CornerRadius = new CornerRadius(corner),
			Padding = (pad ?? new Thickness(10.0)),
			Child = child
		};
	}

	public static FrameworkElement Illu(UIElement drawing, string caption, double width = double.NaN)
	{
		StackPanel stackPanel = new StackPanel();
		stackPanel.Children.Add(drawing);
		if (!string.IsNullOrEmpty(caption))
		{
			stackPanel.Children.Add(new TextBlock
			{
				Text = caption,
				FontSize = 11.0,
				Foreground = PaperInk,
				TextAlignment = TextAlignment.Center,
				TextWrapping = TextWrapping.Wrap,
				LineHeight = 15.0,
				Margin = new Thickness(0.0, 10.0, 0.0, 0.0)
			});
		}
		Border border = Paper(stackPanel, 10.0, new Thickness(12.0, 12.0, 12.0, 10.0));
		if (!double.IsNaN(width))
		{
			border.Width = width;
		}
		return border;
	}

	public static FrameworkElement Hero(UIElement drawing, string caption)
	{
		StackPanel stackPanel = new StackPanel
		{
			HorizontalAlignment = HorizontalAlignment.Center
		};
		stackPanel.Children.Add(drawing);
		StackPanel stackPanel2 = new StackPanel();
		stackPanel2.Children.Add(stackPanel);
		if (!string.IsNullOrEmpty(caption))
		{
			stackPanel2.Children.Add(new TextBlock
			{
				Text = caption,
				FontSize = 10.5,
				Foreground = PaperInk,
				TextAlignment = TextAlignment.Center,
				TextWrapping = TextWrapping.Wrap,
				LineHeight = 14.0,
				Margin = new Thickness(0.0, 7.0, 0.0, 0.0)
			});
		}
		Border border = Paper(stackPanel2, 10.0, new Thickness(10.0, 10.0, 10.0, 8.0));
		border.Margin = new Thickness(0.0, 0.0, 0.0, 9.0);
		return border;
	}
}
