using System;
using System.Globalization;
using System.Text;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Data;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Media.Effects;
using System.Windows.Shapes;

namespace Pykhang.CadPdf.UI;

internal static class Ocean
{
	private sealed class Pal
	{
		public readonly Color CBg900;

		public readonly Color CBg700;

		public readonly Color CBg600;

		public readonly Color CPrimary;

		public readonly Color CLight;

		public readonly Color CSky;

		public readonly Color CPale;

		public readonly Color CIce;

		public readonly Color CCtaInk;

		public readonly Brush Text;

		public readonly Brush Muted;

		public readonly Brush Dim;

		public readonly Brush Primary;

		public readonly Brush Light;

		public readonly Brush Sky;

		public readonly Brush Pale;

		public readonly Brush Ice;

		public readonly Brush Body;

		public readonly Brush InputBg;

		public readonly Brush ChipBg;

		public readonly Brush BorderBr;

		public readonly Brush CardBorder;

		public readonly Brush InputBorder;

		public readonly Brush PanelBorder;

		public readonly Brush SelBg;

		public readonly Brush CtaInk;

		public readonly Brush InputFg;

		public readonly Brush PopupBg;

		public readonly Brush TagBg;

		public readonly Brush GroupBg;

		public readonly Brush ItemHot;

		public readonly Brush RowHot;

		public readonly Brush GridAlt;

		public readonly Brush PipeMain;

		public readonly Brush CardFace;

		public readonly Color CTrack;

		public readonly Color CThumb;

		public readonly Color CInsetTop;

		public readonly Color CInsetBot;

		public readonly Color CCardTop;

		public readonly Color CCardBot;

		public Pal()
		{
			Color bg = Skin.Bg;
			Color func = Skin.Func;
			Color param = Skin.Param;
			Color btn = Skin.Btn;
			Color text = Skin.Text;
			CBg900 = Skin.Deep(bg, 0.3);
			CBg700 = bg;
			CBg600 = Skin.Lift(bg, 0.16);
			CPrimary = btn;
			CLight = Skin.Lighten(btn, 0.28);
			CSky = func;
			CPale = Skin.Lighten(func, 0.2);
			CIce = Skin.Lighten(func, 0.62);
			CCtaInk = Skin.InkOn(CLight);
			Text = Fz(text);
			Muted = Fz(Skin.Mix(text, bg, 0.45));
			Dim = Fz(Skin.Mix(text, bg, 0.68));
			Body = Fz(Skin.Mix(text, bg, 0.2));
			Primary = Fz(CPrimary);
			Light = Fz(CLight);
			Sky = Fz(CSky);
			Pale = Fz(CPale);
			Ice = Fz(CIce);
			CtaInk = Fz(CCtaInk);
			InputFg = Fz(Skin.Mix(text, param, 0.1));
			InputBg = Fz(param);
			ChipBg = Fz(Skin.Alpha(Skin.Deep(bg, 0.55), 0.7));
			BorderBr = Fz(Skin.Alpha(func, 0.15));
			CardBorder = Fz(Skin.Alpha(func, 0.22));
			InputBorder = Fz(Skin.Alpha(func, 0.25));
			PanelBorder = Fz(Skin.Alpha(func, 0.3));
			SelBg = Fz(Skin.Alpha(btn, 0.3));
			PopupBg = Fz(Skin.Deep(bg, 0.22));
			TagBg = Fz(Skin.Deep(bg, 0.18));
			GroupBg = Fz(Skin.Alpha(CLight, 0.08));
			ItemHot = Fz(Skin.Alpha(btn, 0.45));
			RowHot = Fz(Skin.Alpha(func, 0.14));
			GridAlt = Fz(Skin.Alpha(func, 0.08));
			PipeMain = Fz(Skin.Mix(btn, bg, 0.4));
			CardFace = Fz(Skin.Lift(bg, 0.06));
			CTrack = Skin.Deep(bg, 0.6);
			CThumb = Skin.Deep(bg, 0.2);
			CInsetTop = Skin.Deep(bg, 0.62);
			CInsetBot = Skin.Deep(bg, 0.34);
			CCardTop = Skin.Alpha(CLight, 0.13);
			CCardBot = Skin.Alpha(Skin.Deep(bg, 0.25), 0.5);
		}
	}

	private static Pal _pal;

	private static int _palGen = -1;

	public static readonly Brush Danger = Fz(Color.FromRgb(245, 160, 151));

	public static readonly Color CLime = Color.FromRgb(168, 230, 58);

	public static readonly Brush Lime = Fz(CLime);

	public static readonly Brush LimeInk = Fz(Color.FromRgb(10, 28, 6));

	public static readonly FontFamily Font = LoadFont();

	public static bool ShowNotes = false;

	private const string HexNonChuoi = "#C4F04E";

	private const string HexCoDo = "#DA251D";

	private const string HexSaoVang = "#FFFF00";

	private const string HexVienVang = "#FFD34E";

	private const string SaoPath = "M 10.00,4.00 L 11.35,8.15 L 15.71,8.15 L 12.18,10.71 L 13.53,14.85 L 10.00,12.29 L 6.47,14.85 L 7.82,10.71 L 4.29,8.15 L 8.65,8.15 Z";

	private const string SliderXamlFmt = "<ControlTemplate xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation'\n                 xmlns:x='http://schemas.microsoft.com/winfx/2006/xaml'\n                 TargetType='Slider'>\n  <Grid Margin='14,0,14,0' ClipToBounds='False' Background='Transparent'>\n    <Border Height='8' Margin='-14,0,-14,0'\n            Background='{0}' BorderBrush='{1}' BorderThickness='1'\n            VerticalAlignment='Center' Opacity='0.55'/>\n    <Track x:Name='PART_Track' ClipToBounds='False'>\n      <Track.DecreaseRepeatButton>\n        <RepeatButton Command='Slider.DecreaseLarge' VerticalAlignment='Center'>\n          <RepeatButton.Template>\n            <ControlTemplate TargetType='RepeatButton'>\n              <Border Height='8' Margin='-14,0,0,0' VerticalAlignment='Center' Background='{1}'>\n                <Border.Effect>\n                  <DropShadowEffect Color='{1}' BlurRadius='14' ShadowDepth='0' Opacity='0.85'/>\n                </Border.Effect>\n              </Border>\n            </ControlTemplate>\n          </RepeatButton.Template>\n        </RepeatButton>\n      </Track.DecreaseRepeatButton>\n      <Track.IncreaseRepeatButton>\n        <RepeatButton Command='Slider.IncreaseLarge' VerticalAlignment='Center'>\n          <RepeatButton.Template>\n            <ControlTemplate TargetType='RepeatButton'>\n              <Border Height='8' Background='Transparent'/>\n            </ControlTemplate>\n          </RepeatButton.Template>\n        </RepeatButton>\n      </Track.IncreaseRepeatButton>\n      <Track.Thumb>\n        <Thumb Width='20' Height='20'>\n          <Thumb.Template>\n            <ControlTemplate TargetType='Thumb'>\n              <Grid x:Name='num' Width='20' Height='20' Background='Transparent'\n                    RenderTransformOrigin='0.5,0.5'>\n                <Grid.RenderTransform><ScaleTransform ScaleX='1' ScaleY='1'/></Grid.RenderTransform>\n                <Ellipse Fill='{2}' Stroke='{3}' StrokeThickness='1.6'>\n                  <Ellipse.Effect>\n                    <DropShadowEffect Color='{2}' BlurRadius='12' ShadowDepth='0' Opacity='0.9'/>\n                  </Ellipse.Effect>\n                </Ellipse>\n                <Path x:Name='sao' Data='{5}' Fill='{4}' Stretch='Uniform'\n                      Width='12' Height='11.41'\n                      HorizontalAlignment='Center' VerticalAlignment='Center'/>\n              </Grid>\n              <ControlTemplate.Triggers>\n                <Trigger Property='IsMouseOver' Value='True'>\n                  <Setter TargetName='num' Property='RenderTransform'>\n                    <Setter.Value><ScaleTransform ScaleX='1.15' ScaleY='1.15'/></Setter.Value>\n                  </Setter>\n                </Trigger>\n                <Trigger Property='IsDragging' Value='True'>\n                  <Setter TargetName='sao' Property='Fill' Value='#FFFFFF'/>\n                  <Setter TargetName='num' Property='RenderTransform'>\n                    <Setter.Value><ScaleTransform ScaleX='1.28' ScaleY='1.28'/></Setter.Value>\n                  </Setter>\n                </Trigger>\n              </ControlTemplate.Triggers>\n            </ControlTemplate>\n          </Thumb.Template>\n        </Thumb>\n      </Track.Thumb>\n    </Track>\n  </Grid>\n</ControlTemplate>";

	public static readonly string[] C2Glyphs = new string[11]
	{
		"M48 6 V12 L32 26", "M48 6 V16 H36 L28 28", "M48 6 V11 L40 17 V22 L32 28", "M34 6 V11 L44 17 V22 L36 28", "M50 6 V13 L38 21 V28", "M38 6 V9 L48 14 V19 L38 25 L34 28", "M46 6 V9 L36 14 V19 L46 25 L48 28", "M32 6 V28", "M42 6 V16 L32 21 V28", "M46 8 L32 26",
		"M46 6 V13 L34 22 V26"
	};

	private static Pal P
	{
		get
		{
			if (_pal == null || _palGen != Skin.Version)
			{
				_pal = new Pal();
				_palGen = Skin.Version;
			}
			return _pal;
		}
	}

	public static Color CBg900 => P.CBg900;

	public static Color CBg700 => P.CBg700;

	public static Color CBg600 => P.CBg600;

	public static Color CPrimary => P.CPrimary;

	public static Color CLight => P.CLight;

	public static Color CSky => P.CSky;

	public static Color CPale => P.CPale;

	public static Color CIce => P.CIce;

	public static Brush Text => P.Text;

	public static Brush Muted => P.Muted;

	public static Brush Dim => P.Dim;

	public static Brush Primary => P.Primary;

	public static Brush Light => P.Light;

	public static Brush Sky => P.Sky;

	public static Brush Pale => P.Pale;

	public static Brush Ice => P.Ice;

	public static Brush Body => P.Body;

	public static Brush InputBg => P.InputBg;

	public static Brush ChipBg => P.ChipBg;

	public static Brush BorderBr => P.BorderBr;

	public static Brush CardBorder => P.CardBorder;

	public static Brush InputBorder => P.InputBorder;

	public static Brush PanelBorder => P.PanelBorder;

	public static Brush SelBg => P.SelBg;

	public static Brush PipeMain => P.PipeMain;

	public static Brush CardFace => P.CardFace;

	public static Brush CtaInk => P.CtaInk;

	public static Brush InputFg => P.InputFg;

	private static FontFamily LoadFont()
	{
		return new FontFamily("Segoe UI");
	}

	private static Brush Fz(Color c)
	{
		SolidColorBrush solidColorBrush = new SolidColorBrush(c);
		((Freezable)solidColorBrush).Freeze();
		return solidColorBrush;
	}

	public static Brush PanelBg()
	{
		//IL_0019: Unknown result type (might be due to invalid IL or missing references)
		//IL_0037: Unknown result type (might be due to invalid IL or missing references)
		LinearGradientBrush linearGradientBrush = new LinearGradientBrush
		{
			StartPoint = new Point(0.41, 0.0),
			EndPoint = new Point(0.59, 1.0),
			GradientStops = 
			{
				new GradientStop(CBg900, 0.0),
				new GradientStop(CBg700, 0.45),
				new GradientStop(CBg600, 1.0)
			}
		};
		((Freezable)linearGradientBrush).Freeze();
		return linearGradientBrush;
	}

	public static UIElement Moon(double cx, double cy)
	{
		//IL_001f: Unknown result type (might be due to invalid IL or missing references)
		//IL_002d: Unknown result type (might be due to invalid IL or missing references)
		Grid grid = new Grid
		{
			IsHitTestVisible = false
		};
		RadialGradientBrush radialGradientBrush = new RadialGradientBrush
		{
			MappingMode = BrushMappingMode.Absolute,
			Center = new Point(cx, cy),
			GradientOrigin = new Point(cx, cy),
			RadiusX = 560.0,
			RadiusY = 560.0,
			GradientStops = 
			{
				new GradientStop(Skin.Alpha(CPale, 0.28), 0.0),
				new GradientStop(Skin.Alpha(CSky, 0.14), 0.35),
				new GradientStop(Skin.Alpha(CSky, 0.05), 0.6),
				new GradientStop(Skin.Alpha(CSky, 0.0), 0.78)
			}
		};
		((Freezable)radialGradientBrush).Freeze();
		Border border = new Border
		{
			Background = radialGradientBrush
		};
		grid.Children.Add(border);
		RadialGradientBrush radialGradientBrush2 = new RadialGradientBrush
		{
			GradientStops = 
			{
				new GradientStop(Skin.Alpha(Skin.Lighten(CPale, 0.45), 0.5), 0.0),
				new GradientStop(Skin.Alpha(CPale, 0.22), 0.4),
				new GradientStop(Skin.Alpha(CPale, 0.0), 0.68)
			}
		};
		((Freezable)radialGradientBrush2).Freeze();
		Border border2 = new Border
		{
			Width = 120.0,
			Height = 120.0,
			Background = radialGradientBrush2,
			HorizontalAlignment = HorizontalAlignment.Left,
			VerticalAlignment = VerticalAlignment.Top,
			Margin = new Thickness(cx - 60.0, cy - 60.0, 0.0, 0.0)
		};
		grid.Children.Add(border2);
		Breathe(border);
		Breathe(border2);
		return grid;
	}

	private static void Breathe(UIElement el)
	{
		el.Opacity = 0.8;
		DoubleAnimation animation = new DoubleAnimation(0.8, 1.0, new Duration(TimeSpan.FromSeconds(2.5)))
		{
			AutoReverse = true,
			RepeatBehavior = RepeatBehavior.Forever,
			EasingFunction = new SineEase
			{
				EasingMode = EasingMode.EaseInOut
			}
		};
		el.BeginAnimation(UIElement.OpacityProperty, animation);
	}

	public static Border LogoMoon(double size, UIElement child)
	{
		return new Border
		{
			Width = size,
			Height = size,
			Background = Brushes.Transparent,
			Child = child,
			Effect = new DropShadowEffect
			{
				Color = Skin.Lighten(CPale, 0.35),
				BlurRadius = 26.0,
				ShadowDepth = 0.0,
				Opacity = 0.8
			}
		};
	}

	public static string Track(string s)
	{
		if (string.IsNullOrEmpty(s))
		{
			return s;
		}
		StringBuilder stringBuilder = new StringBuilder(s.Length * 2);
		for (int i = 0; i < s.Length; i++)
		{
			stringBuilder.Append(s[i]);
			if (i < s.Length - 1)
			{
				stringBuilder.Append('\u200a');
			}
		}
		return stringBuilder.ToString();
	}

	public static TextBlock TitleVi(string s, double size = 20.0)
	{
		return new TextBlock
		{
			Text = s,
			FontFamily = Font,
			FontSize = size,
			FontWeight = FontWeights.Bold,
			Foreground = Text,
			TextWrapping = TextWrapping.Wrap
		};
	}

	public static TextBlock TitleEn(string s, double size = 11.0)
	{
		return new TextBlock
		{
			Text = Track(s.ToUpperInvariant()),
			FontFamily = Font,
			FontSize = size,
			Foreground = Sky,
			Margin = new Thickness(0.0, 2.0, 0.0, 0.0),
			TextWrapping = TextWrapping.Wrap
		};
	}

	public static UIElement Brand()
	{
		StackPanel stackPanel = new StackPanel
		{
			VerticalAlignment = VerticalAlignment.Center
		};
		stackPanel.Children.Add(new TextBlock
		{
			Text = "\"Nhanh hơn, hiệu quả hơn!\"",
			FontFamily = Font,
			FontSize = 12.5,
			FontStyle = FontStyles.Italic,
			FontWeight = FontWeights.Medium,
			Foreground = Pale,
			TextAlignment = TextAlignment.Right
		});
		stackPanel.Children.Add(new TextBlock
		{
			Text = Track("PYKHANG"),
			FontFamily = Font,
			FontSize = 9.0,
			Foreground = Dim,
			TextAlignment = TextAlignment.Right,
			Margin = new Thickness(0.0, 2.0, 0.0, 0.0)
		});
		return stackPanel;
	}

	public static Border Card(UIElement child, Thickness? pad = null)
	{
		//IL_0019: Unknown result type (might be due to invalid IL or missing references)
		//IL_0037: Unknown result type (might be due to invalid IL or missing references)
		LinearGradientBrush linearGradientBrush = new LinearGradientBrush
		{
			StartPoint = new Point(0.45, 0.0),
			EndPoint = new Point(0.55, 1.0),
			GradientStops = 
			{
				new GradientStop(P.CCardTop, 0.0),
				new GradientStop(P.CCardBot, 1.0)
			}
		};
		((Freezable)linearGradientBrush).Freeze();
		return new Border
		{
			Background = linearGradientBrush,
			BorderBrush = CardBorder,
			BorderThickness = new Thickness(1.0),
			CornerRadius = new CornerRadius(18.0),
			Padding = (pad ?? new Thickness(16.0, 14.0, 16.0, 14.0)),
			Margin = new Thickness(0.0, 0.0, 0.0, 12.0),
			Child = child
		};
	}

	public static TextBlock Sect(string s)
	{
		return new TextBlock
		{
			Text = Track(s.ToUpperInvariant()),
			FontFamily = Font,
			FontSize = 11.5,
			FontWeight = FontWeights.Bold,
			Foreground = Sky,
			Margin = new Thickness(0.0, 0.0, 0.0, 10.0)
		};
	}

	public static T Note<T>(T el) where T : UIElement
	{
		if (el != null && !ShowNotes)
		{
			el.Visibility = Visibility.Collapsed;
		}
		return el;
	}

	public static TextBlock Lbl(string s)
	{
		return new TextBlock
		{
			Text = s.ToUpperInvariant(),
			FontFamily = Font,
			FontSize = 10.0,
			FontWeight = FontWeights.SemiBold,
			Foreground = Muted,
			TextWrapping = TextWrapping.Wrap,
			Margin = new Thickness(0.0, 0.0, 0.0, 5.0)
		};
	}

	public static Border Input(TextBox t)
	{
		t.Background = Brushes.Transparent;
		t.BorderThickness = new Thickness(0.0);
		t.Foreground = InputFg;
		t.CaretBrush = Ice;
		t.SelectionBrush = Light;
		t.FontFamily = Font;
		t.VerticalContentAlignment = VerticalAlignment.Center;
		Border wrap = new Border
		{
			Background = InputBg,
			BorderBrush = InputBorder,
			BorderThickness = new Thickness(1.0),
			CornerRadius = new CornerRadius(10.0),
			Padding = new Thickness(9.0, 6.0, 9.0, 6.0),
			Child = t
		};
		t.GotKeyboardFocus += delegate
		{
			wrap.BorderBrush = Light;
			wrap.Effect = new DropShadowEffect
			{
				Color = CLight,
				BlurRadius = 10.0,
				ShadowDepth = 0.0,
				Opacity = 0.45
			};
		};
		t.LostKeyboardFocus += delegate
		{
			wrap.BorderBrush = InputBorder;
			wrap.Effect = null;
		};
		return wrap;
	}

	public static void StyleCombo(ComboBox c)
	{
		c.FontFamily = Font;
		c.Foreground = InputFg;
		c.Cursor = Cursors.Hand;
		FrameworkElementFactory frameworkElementFactory = new FrameworkElementFactory(typeof(Border));
		frameworkElementFactory.SetValue(Border.BackgroundProperty, InputBg);
		frameworkElementFactory.SetValue(Border.BorderBrushProperty, InputBorder);
		frameworkElementFactory.SetValue(Border.BorderThicknessProperty, new Thickness(1.0));
		frameworkElementFactory.SetValue(Border.CornerRadiusProperty, new CornerRadius(10.0));
		FrameworkElementFactory frameworkElementFactory2 = new FrameworkElementFactory(typeof(Path));
		frameworkElementFactory2.SetValue(Path.DataProperty, Geometry.Parse("M 0 0 L 4.5 4.5 L 9 0"));
		frameworkElementFactory2.SetValue(Shape.StrokeProperty, Sky);
		frameworkElementFactory2.SetValue(Shape.StrokeThicknessProperty, 1.6);
		frameworkElementFactory2.SetValue(FrameworkElement.HorizontalAlignmentProperty, HorizontalAlignment.Right);
		frameworkElementFactory2.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
		frameworkElementFactory2.SetValue(FrameworkElement.MarginProperty, new Thickness(0.0, 1.0, 10.0, 0.0));
		frameworkElementFactory.AppendChild(frameworkElementFactory2);
		ControlTemplate value = new ControlTemplate(typeof(ToggleButton))
		{
			VisualTree = frameworkElementFactory
		};
		FrameworkElementFactory frameworkElementFactory3 = new FrameworkElementFactory(typeof(Grid));
		FrameworkElementFactory frameworkElementFactory4 = new FrameworkElementFactory(typeof(ToggleButton));
		frameworkElementFactory4.SetValue(Control.TemplateProperty, value);
		frameworkElementFactory4.SetValue(UIElement.FocusableProperty, false);
		frameworkElementFactory4.SetValue(ButtonBase.ClickModeProperty, ClickMode.Press);
		frameworkElementFactory4.SetBinding(ToggleButton.IsCheckedProperty, new Binding("IsDropDownOpen")
		{
			RelativeSource = new RelativeSource(RelativeSourceMode.TemplatedParent),
			Mode = BindingMode.TwoWay
		});
		frameworkElementFactory3.AppendChild(frameworkElementFactory4);
		FrameworkElementFactory frameworkElementFactory5 = new FrameworkElementFactory(typeof(ContentPresenter));
		frameworkElementFactory5.SetBinding(ContentPresenter.ContentProperty, new Binding("SelectionBoxItem")
		{
			RelativeSource = new RelativeSource(RelativeSourceMode.TemplatedParent)
		});
		frameworkElementFactory5.SetValue(FrameworkElement.MarginProperty, new Thickness(10.0, 5.0, 26.0, 6.0));
		frameworkElementFactory5.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
		frameworkElementFactory5.SetValue(UIElement.IsHitTestVisibleProperty, false);
		frameworkElementFactory3.AppendChild(frameworkElementFactory5);
		FrameworkElementFactory frameworkElementFactory6 = new FrameworkElementFactory(typeof(Border));
		frameworkElementFactory6.SetValue(Border.BackgroundProperty, P.PopupBg);
		frameworkElementFactory6.SetValue(Border.BorderBrushProperty, PanelBorder);
		frameworkElementFactory6.SetValue(Border.BorderThicknessProperty, new Thickness(1.0));
		frameworkElementFactory6.SetValue(Border.CornerRadiusProperty, new CornerRadius(10.0));
		frameworkElementFactory6.SetValue(FrameworkElement.MarginProperty, new Thickness(0.0, 3.0, 0.0, 0.0));
		frameworkElementFactory6.SetBinding(FrameworkElement.MinWidthProperty, new Binding("ActualWidth")
		{
			RelativeSource = new RelativeSource(RelativeSourceMode.TemplatedParent)
		});
		FrameworkElementFactory frameworkElementFactory7 = new FrameworkElementFactory(typeof(ScrollViewer));
		frameworkElementFactory7.SetValue(FrameworkElement.MaxHeightProperty, 320.0);
		frameworkElementFactory7.SetValue(ScrollViewer.VerticalScrollBarVisibilityProperty, ScrollBarVisibility.Auto);
		FrameworkElementFactory frameworkElementFactory8 = new FrameworkElementFactory(typeof(ItemsPresenter));
		frameworkElementFactory8.SetValue(FrameworkElement.MarginProperty, new Thickness(4.0));
		frameworkElementFactory7.AppendChild(frameworkElementFactory8);
		frameworkElementFactory6.AppendChild(frameworkElementFactory7);
		FrameworkElementFactory frameworkElementFactory9 = new FrameworkElementFactory(typeof(Popup));
		frameworkElementFactory9.Name = "PART_Popup";
		frameworkElementFactory9.SetValue(Popup.AllowsTransparencyProperty, true);
		frameworkElementFactory9.SetValue(Popup.PlacementProperty, PlacementMode.Bottom);
		frameworkElementFactory9.SetValue(Popup.PopupAnimationProperty, PopupAnimation.Fade);
		frameworkElementFactory9.SetBinding(Popup.IsOpenProperty, new Binding("IsDropDownOpen")
		{
			RelativeSource = new RelativeSource(RelativeSourceMode.TemplatedParent)
		});
		frameworkElementFactory9.AppendChild(frameworkElementFactory6);
		frameworkElementFactory3.AppendChild(frameworkElementFactory9);
		c.Template = new ControlTemplate(typeof(ComboBox))
		{
			VisualTree = frameworkElementFactory3
		};
		FrameworkElementFactory frameworkElementFactory10 = new FrameworkElementFactory(typeof(Border));
		frameworkElementFactory10.Name = "bd";
		frameworkElementFactory10.SetValue(Border.BackgroundProperty, Brushes.Transparent);
		frameworkElementFactory10.SetValue(Border.CornerRadiusProperty, new CornerRadius(7.0));
		frameworkElementFactory10.SetValue(Border.PaddingProperty, new Thickness(9.0, 5.0, 9.0, 5.0));
		FrameworkElementFactory child = new FrameworkElementFactory(typeof(ContentPresenter));
		frameworkElementFactory10.AppendChild(child);
		ControlTemplate controlTemplate = new ControlTemplate(typeof(ComboBoxItem))
		{
			VisualTree = frameworkElementFactory10
		};
		Trigger trigger = new Trigger
		{
			Property = ComboBoxItem.IsHighlightedProperty,
			Value = true
		};
		trigger.Setters.Add(new Setter(Border.BackgroundProperty, P.ItemHot, "bd"));
		controlTemplate.Triggers.Add(trigger);
		Trigger trigger2 = new Trigger
		{
			Property = ListBoxItem.IsSelectedProperty,
			Value = true
		};
		trigger2.Setters.Add(new Setter(Border.BackgroundProperty, SelBg, "bd"));
		trigger2.Setters.Add(new Setter(Control.ForegroundProperty, Brushes.White));
		controlTemplate.Triggers.Add(trigger2);
		Style style = new Style(typeof(ComboBoxItem));
		style.Setters.Add(new Setter(Control.TemplateProperty, controlTemplate));
		style.Setters.Add(new Setter(Control.ForegroundProperty, Body));
		style.Setters.Add(new Setter(FrameworkElement.CursorProperty, Cursors.Hand));
		c.ItemContainerStyle = style;
	}

	public static Button Cta(string text)
	{
		//IL_0019: Unknown result type (might be due to invalid IL or missing references)
		//IL_0037: Unknown result type (might be due to invalid IL or missing references)
		LinearGradientBrush linearGradientBrush = new LinearGradientBrush
		{
			StartPoint = new Point(0.5, 0.0),
			EndPoint = new Point(0.5, 1.0),
			GradientStops = 
			{
				new GradientStop(CPale, 0.0),
				new GradientStop(CLight, 0.45),
				new GradientStop(CPrimary, 1.0)
			}
		};
		((Freezable)linearGradientBrush).Freeze();
		return new Button
		{
			Content = text,
			FontFamily = Font,
			FontSize = 13.0,
			FontWeight = FontWeights.Bold,
			Foreground = CtaInk,
			Background = linearGradientBrush,
			MinWidth = 128.0,
			Height = 38.0,
			Margin = new Thickness(7.0, 0.0, 0.0, 0.0),
			Cursor = Cursors.Hand,
			Template = BtnTemplate(14.0, null, cta: true)
		};
	}

	public static Button Btn(string text)
	{
		return new Button
		{
			Content = text,
			FontFamily = Font,
			FontSize = 13.0,
			FontWeight = FontWeights.SemiBold,
			Foreground = Muted,
			Background = ChipBg,
			MinWidth = 104.0,
			Height = 38.0,
			Margin = new Thickness(7.0, 0.0, 0.0, 0.0),
			Cursor = Cursors.Hand,
			Template = BtnTemplate(14.0, PanelBorder, cta: false)
		};
	}

	private static ControlTemplate BtnTemplate(double corner, Brush border, bool cta)
	{
		FrameworkElementFactory frameworkElementFactory = new FrameworkElementFactory(typeof(Border));
		frameworkElementFactory.Name = "bd";
		frameworkElementFactory.SetValue(Border.CornerRadiusProperty, new CornerRadius(corner));
		frameworkElementFactory.SetBinding(Border.BackgroundProperty, new Binding("Background")
		{
			RelativeSource = new RelativeSource(RelativeSourceMode.TemplatedParent)
		});
		if (border != null)
		{
			frameworkElementFactory.SetValue(Border.BorderBrushProperty, border);
			frameworkElementFactory.SetValue(Border.BorderThicknessProperty, new Thickness(1.0));
		}
		if (cta)
		{
			frameworkElementFactory.SetValue(UIElement.EffectProperty, new DropShadowEffect
			{
				Color = CPrimary,
				BlurRadius = 20.0,
				Direction = 270.0,
				ShadowDepth = 4.0,
				Opacity = 0.5
			});
		}
		FrameworkElementFactory frameworkElementFactory2 = new FrameworkElementFactory(typeof(ContentPresenter));
		frameworkElementFactory2.SetValue(FrameworkElement.HorizontalAlignmentProperty, HorizontalAlignment.Center);
		frameworkElementFactory2.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
		frameworkElementFactory2.SetValue(FrameworkElement.MarginProperty, new Thickness(20.0, 4.0, 20.0, 5.0));
		frameworkElementFactory.AppendChild(frameworkElementFactory2);
		ControlTemplate controlTemplate = new ControlTemplate(typeof(Button))
		{
			VisualTree = frameworkElementFactory
		};
		Trigger trigger = new Trigger
		{
			Property = UIElement.IsMouseOverProperty,
			Value = true
		};
		if (cta)
		{
			trigger.Setters.Add(new Setter(UIElement.EffectProperty, new DropShadowEffect
			{
				Color = CPrimary,
				BlurRadius = 26.0,
				Direction = 270.0,
				ShadowDepth = 5.0,
				Opacity = 0.7
			}, "bd"));
		}
		else
		{
			trigger.Setters.Add(new Setter(Border.BorderBrushProperty, Light, "bd"));
		}
		controlTemplate.Triggers.Add(trigger);
		Trigger trigger2 = new Trigger
		{
			Property = ButtonBase.IsPressedProperty,
			Value = true
		};
		trigger2.Setters.Add(new Setter(FrameworkElement.MarginProperty, new Thickness(0.0, 1.5, 0.0, -1.5), "bd"));
		controlTemplate.Triggers.Add(trigger2);
		Trigger trigger3 = new Trigger
		{
			Property = UIElement.IsEnabledProperty,
			Value = false
		};
		trigger3.Setters.Add(new Setter(UIElement.OpacityProperty, 0.45));
		controlTemplate.Triggers.Add(trigger3);
		return controlTemplate;
	}

	public static void StyleCheck(CheckBox c)
	{
		c.FontFamily = Font;
		c.Foreground = Body;
		c.Cursor = Cursors.Hand;
		FrameworkElementFactory frameworkElementFactory = new FrameworkElementFactory(typeof(StackPanel));
		frameworkElementFactory.SetValue(StackPanel.OrientationProperty, Orientation.Horizontal);
		FrameworkElementFactory frameworkElementFactory2 = new FrameworkElementFactory(typeof(Border));
		frameworkElementFactory2.Name = "box";
		frameworkElementFactory2.SetValue(FrameworkElement.WidthProperty, 16.0);
		frameworkElementFactory2.SetValue(FrameworkElement.HeightProperty, 16.0);
		frameworkElementFactory2.SetValue(Border.CornerRadiusProperty, new CornerRadius(4.0));
		frameworkElementFactory2.SetValue(Border.BackgroundProperty, InputBg);
		frameworkElementFactory2.SetValue(Border.BorderBrushProperty, InputBorder);
		frameworkElementFactory2.SetValue(Border.BorderThicknessProperty, new Thickness(1.0));
		frameworkElementFactory2.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
		FrameworkElementFactory frameworkElementFactory3 = new FrameworkElementFactory(typeof(Path));
		frameworkElementFactory3.Name = "tick";
		frameworkElementFactory3.SetValue(Path.DataProperty, Geometry.Parse("M 2.5 6.5 L 6 10 L 11.5 3.5"));
		frameworkElementFactory3.SetValue(Shape.StrokeProperty, Sky);
		frameworkElementFactory3.SetValue(Shape.StrokeThicknessProperty, 1.9);
		frameworkElementFactory3.SetValue(Shape.StrokeStartLineCapProperty, PenLineCap.Round);
		frameworkElementFactory3.SetValue(Shape.StrokeEndLineCapProperty, PenLineCap.Round);
		frameworkElementFactory3.SetValue(FrameworkElement.MarginProperty, new Thickness(1.0, 1.0, 0.0, 0.0));
		frameworkElementFactory3.SetValue(UIElement.VisibilityProperty, Visibility.Collapsed);
		frameworkElementFactory2.AppendChild(frameworkElementFactory3);
		frameworkElementFactory.AppendChild(frameworkElementFactory2);
		FrameworkElementFactory frameworkElementFactory4 = new FrameworkElementFactory(typeof(ContentPresenter));
		frameworkElementFactory4.SetValue(FrameworkElement.MarginProperty, new Thickness(8.0, 0.0, 0.0, 0.0));
		frameworkElementFactory4.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
		frameworkElementFactory.AppendChild(frameworkElementFactory4);
		ControlTemplate controlTemplate = new ControlTemplate(typeof(CheckBox))
		{
			VisualTree = frameworkElementFactory
		};
		Trigger trigger = new Trigger
		{
			Property = ToggleButton.IsCheckedProperty,
			Value = true
		};
		trigger.Setters.Add(new Setter(UIElement.VisibilityProperty, Visibility.Visible, "tick"));
		trigger.Setters.Add(new Setter(Border.BorderBrushProperty, Light, "box"));
		controlTemplate.Triggers.Add(trigger);
		Trigger trigger2 = new Trigger
		{
			Property = UIElement.IsMouseOverProperty,
			Value = true
		};
		trigger2.Setters.Add(new Setter(Border.BorderBrushProperty, Light, "box"));
		controlTemplate.Triggers.Add(trigger2);
		c.Template = controlTemplate;
	}

	public static void StyleCheckCard(CheckBox c, double minWidth = 0.0)
	{
		c.FontFamily = Font;
		c.Foreground = Body;
		c.Cursor = Cursors.Hand;
		c.HorizontalContentAlignment = HorizontalAlignment.Left;
		if (minWidth > 0.0)
		{
			c.MinWidth = minWidth;
		}
		FrameworkElementFactory frameworkElementFactory = new FrameworkElementFactory(typeof(Border));
		frameworkElementFactory.Name = "card";
		frameworkElementFactory.SetValue(Border.CornerRadiusProperty, new CornerRadius(10.0));
		frameworkElementFactory.SetValue(Border.BackgroundProperty, ChipBg);
		frameworkElementFactory.SetValue(Border.BorderBrushProperty, BorderBr);
		frameworkElementFactory.SetValue(Border.BorderThicknessProperty, new Thickness(1.0));
		frameworkElementFactory.SetValue(Border.PaddingProperty, new Thickness(9.0, 6.0, 11.0, 7.0));
		FrameworkElementFactory frameworkElementFactory2 = new FrameworkElementFactory(typeof(StackPanel));
		frameworkElementFactory2.SetValue(StackPanel.OrientationProperty, Orientation.Horizontal);
		FrameworkElementFactory frameworkElementFactory3 = new FrameworkElementFactory(typeof(Border));
		frameworkElementFactory3.Name = "box";
		frameworkElementFactory3.SetValue(FrameworkElement.WidthProperty, 15.0);
		frameworkElementFactory3.SetValue(FrameworkElement.HeightProperty, 15.0);
		frameworkElementFactory3.SetValue(Border.CornerRadiusProperty, new CornerRadius(4.0));
		frameworkElementFactory3.SetValue(Border.BackgroundProperty, InputBg);
		frameworkElementFactory3.SetValue(Border.BorderBrushProperty, InputBorder);
		frameworkElementFactory3.SetValue(Border.BorderThicknessProperty, new Thickness(1.0));
		frameworkElementFactory3.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
		FrameworkElementFactory frameworkElementFactory4 = new FrameworkElementFactory(typeof(Path));
		frameworkElementFactory4.Name = "tick";
		frameworkElementFactory4.SetValue(Path.DataProperty, Geometry.Parse("M 2.5 6.2 L 5.6 9.4 L 10.8 3.2"));
		frameworkElementFactory4.SetValue(Shape.StrokeProperty, Sky);
		frameworkElementFactory4.SetValue(Shape.StrokeThicknessProperty, 2.0);
		frameworkElementFactory4.SetValue(Shape.StrokeStartLineCapProperty, PenLineCap.Round);
		frameworkElementFactory4.SetValue(Shape.StrokeEndLineCapProperty, PenLineCap.Round);
		frameworkElementFactory4.SetValue(FrameworkElement.MarginProperty, new Thickness(0.6, 0.6, 0.0, 0.0));
		frameworkElementFactory4.SetValue(UIElement.VisibilityProperty, Visibility.Collapsed);
		frameworkElementFactory3.AppendChild(frameworkElementFactory4);
		frameworkElementFactory2.AppendChild(frameworkElementFactory3);
		FrameworkElementFactory frameworkElementFactory5 = new FrameworkElementFactory(typeof(ContentPresenter));
		frameworkElementFactory5.SetValue(FrameworkElement.MarginProperty, new Thickness(9.0, 0.0, 0.0, 0.0));
		frameworkElementFactory5.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
		frameworkElementFactory2.AppendChild(frameworkElementFactory5);
		frameworkElementFactory.AppendChild(frameworkElementFactory2);
		ControlTemplate controlTemplate = new ControlTemplate(typeof(CheckBox))
		{
			VisualTree = frameworkElementFactory
		};
		Trigger trigger = new Trigger
		{
			Property = ToggleButton.IsCheckedProperty,
			Value = true
		};
		trigger.Setters.Add(new Setter(UIElement.VisibilityProperty, Visibility.Visible, "tick"));
		trigger.Setters.Add(new Setter(Border.BorderBrushProperty, Sky, "card"));
		trigger.Setters.Add(new Setter(Border.BackgroundProperty, SelBg, "card"));
		trigger.Setters.Add(new Setter(Border.BorderBrushProperty, Light, "box"));
		trigger.Setters.Add(new Setter(UIElement.EffectProperty, new DropShadowEffect
		{
			Color = CLight,
			BlurRadius = 14.0,
			ShadowDepth = 0.0,
			Opacity = 0.35
		}, "card"));
		controlTemplate.Triggers.Add(trigger);
		Trigger trigger2 = new Trigger
		{
			Property = UIElement.IsMouseOverProperty,
			Value = true
		};
		trigger2.Setters.Add(new Setter(Border.BorderBrushProperty, Light, "card"));
		controlTemplate.Triggers.Add(trigger2);
		Trigger trigger3 = new Trigger
		{
			Property = UIElement.IsEnabledProperty,
			Value = false
		};
		trigger3.Setters.Add(new Setter(UIElement.OpacityProperty, 0.45));
		controlTemplate.Triggers.Add(trigger3);
		c.Template = controlTemplate;
	}

	public static Border Group(string title, UIElement child, Thickness? pad = null)
	{
		Grid grid = new Grid();
		Border element = new Border
		{
			Background = P.GroupBg,
			BorderBrush = BorderBr,
			BorderThickness = new Thickness(1.0),
			CornerRadius = new CornerRadius(12.0),
			Padding = (pad ?? new Thickness(11.0, 15.0, 11.0, 10.0)),
			Child = child
		};
		grid.Children.Add(element);
		if (!string.IsNullOrEmpty(title))
		{
			Border element2 = new Border
			{
				Background = P.TagBg,
				CornerRadius = new CornerRadius(6.0),
				Padding = new Thickness(7.0, 1.0, 7.0, 2.0),
				Margin = new Thickness(11.0, -7.0, 0.0, 0.0),
				HorizontalAlignment = HorizontalAlignment.Left,
				VerticalAlignment = VerticalAlignment.Top,
				Child = new TextBlock
				{
					Text = Track(title.ToUpperInvariant()),
					FontFamily = Font,
					FontSize = 10.0,
					FontWeight = FontWeights.Bold,
					Foreground = Sky
				}
			};
			grid.Children.Add(element2);
		}
		return new Border
		{
			Child = grid,
			Margin = new Thickness(0.0, 8.0, 12.0, 4.0),
			Background = Brushes.Transparent
		};
	}

	public static void StyleList(ListBox l)
	{
		if (l != null)
		{
			l.FontFamily = Font;
			l.Background = InputBg;
			l.BorderBrush = InputBorder;
			l.BorderThickness = new Thickness(1.0);
			l.Foreground = Body;
			l.ItemContainerStyle = RowStyle(typeof(ListBoxItem));
		}
	}

	public static void StyleView(ListView v)
	{
		if (v != null)
		{
			v.FontFamily = Font;
			v.Background = InputBg;
			v.BorderBrush = InputBorder;
			v.BorderThickness = new Thickness(1.0);
			v.Foreground = Body;
			v.ItemContainerStyle = RowStyle(typeof(ListViewItem));
			Style style = new Style(typeof(GridViewColumnHeader));
			style.Setters.Add(new Setter(Control.BackgroundProperty, ChipBg));
			style.Setters.Add(new Setter(Control.ForegroundProperty, Sky));
			style.Setters.Add(new Setter(Control.BorderBrushProperty, BorderBr));
			style.Setters.Add(new Setter(Control.BorderThicknessProperty, new Thickness(0.0, 0.0, 1.0, 1.0)));
			style.Setters.Add(new Setter(Control.FontWeightProperty, FontWeights.Bold));
			style.Setters.Add(new Setter(Control.FontSizeProperty, 11.0));
			style.Setters.Add(new Setter(Control.PaddingProperty, new Thickness(8.0, 6.0, 8.0, 6.0)));
			style.Setters.Add(new Setter(Control.HorizontalContentAlignmentProperty, HorizontalAlignment.Left));
			if (v.View is GridView gridView)
			{
				gridView.ColumnHeaderContainerStyle = style;
			}
		}
	}

	public static void StyleGrid(DataGrid g)
	{
		if (g != null)
		{
			g.FontFamily = Font;
			g.Background = InputBg;
			g.BorderBrush = InputBorder;
			g.BorderThickness = new Thickness(1.0);
			g.Foreground = Body;
			g.RowBackground = Brushes.Transparent;
			g.AlternatingRowBackground = P.GridAlt;
			g.HorizontalGridLinesBrush = BorderBr;
			g.VerticalGridLinesBrush = BorderBr;
			Style style = new Style(typeof(DataGridColumnHeader));
			style.Setters.Add(new Setter(Control.BackgroundProperty, ChipBg));
			style.Setters.Add(new Setter(Control.ForegroundProperty, Sky));
			style.Setters.Add(new Setter(Control.BorderBrushProperty, BorderBr));
			style.Setters.Add(new Setter(Control.BorderThicknessProperty, new Thickness(0.0, 0.0, 1.0, 1.0)));
			style.Setters.Add(new Setter(Control.FontWeightProperty, FontWeights.Bold));
			style.Setters.Add(new Setter(Control.FontSizeProperty, 11.0));
			style.Setters.Add(new Setter(Control.PaddingProperty, new Thickness(8.0, 6.0, 8.0, 6.0)));
			g.ColumnHeaderStyle = style;
			Style style2 = new Style(typeof(DataGridCell));
			style2.Setters.Add(new Setter(Control.BackgroundProperty, Brushes.Transparent));
			style2.Setters.Add(new Setter(Control.ForegroundProperty, Body));
			style2.Setters.Add(new Setter(Control.BorderThicknessProperty, new Thickness(0.0)));
			style2.Setters.Add(new Setter(Control.PaddingProperty, new Thickness(6.0, 3.0, 6.0, 3.0)));
			Trigger trigger = new Trigger
			{
				Property = DataGridCell.IsSelectedProperty,
				Value = true
			};
			trigger.Setters.Add(new Setter(Control.BackgroundProperty, Lime));
			trigger.Setters.Add(new Setter(Control.ForegroundProperty, LimeInk));
			trigger.Setters.Add(new Setter(Control.FontWeightProperty, FontWeights.SemiBold));
			style2.Triggers.Add(trigger);
			g.CellStyle = style2;
			Style style3 = new Style(typeof(DataGridRow));
			style3.Setters.Add(new Setter(Control.ForegroundProperty, Body));
			Trigger trigger2 = new Trigger
			{
				Property = DataGridRow.IsSelectedProperty,
				Value = true
			};
			trigger2.Setters.Add(new Setter(UIElement.EffectProperty, new DropShadowEffect
			{
				Color = CLime,
				BlurRadius = 18.0,
				ShadowDepth = 0.0,
				Opacity = 0.75
			}));
			style3.Triggers.Add(trigger2);
			g.RowStyle = style3;
		}
	}

	private static Style RowStyle(Type itemType)
	{
		Style style = new Style(itemType);
		style.Setters.Add(new Setter(Control.BackgroundProperty, Brushes.Transparent));
		style.Setters.Add(new Setter(Control.ForegroundProperty, Body));
		style.Setters.Add(new Setter(Control.BorderThicknessProperty, new Thickness(0.0)));
		style.Setters.Add(new Setter(Control.PaddingProperty, new Thickness(7.0, 4.0, 7.0, 4.0)));
		style.Setters.Add(new Setter(Control.HorizontalContentAlignmentProperty, HorizontalAlignment.Stretch));
		Trigger trigger = new Trigger
		{
			Property = UIElement.IsMouseOverProperty,
			Value = true
		};
		trigger.Setters.Add(new Setter(Control.BackgroundProperty, P.RowHot));
		style.Triggers.Add(trigger);
		Trigger trigger2 = new Trigger();
		trigger2.Property = ((itemType == typeof(ListBoxItem)) ? ListBoxItem.IsSelectedProperty : ListBoxItem.IsSelectedProperty);
		trigger2.Value = true;
		Trigger trigger3 = trigger2;
		trigger3.Setters.Add(new Setter(Control.BackgroundProperty, SelBg));
		trigger3.Setters.Add(new Setter(Control.ForegroundProperty, Text));
		style.Triggers.Add(trigger3);
		return style;
	}

	public static void StyleRadio(RadioButton r)
	{
		r.FontFamily = Font;
		r.Foreground = Body;
		r.Cursor = Cursors.Hand;
		FrameworkElementFactory frameworkElementFactory = new FrameworkElementFactory(typeof(StackPanel));
		frameworkElementFactory.SetValue(StackPanel.OrientationProperty, Orientation.Horizontal);
		FrameworkElementFactory frameworkElementFactory2 = new FrameworkElementFactory(typeof(Border));
		frameworkElementFactory2.Name = "ring";
		frameworkElementFactory2.SetValue(FrameworkElement.WidthProperty, 16.0);
		frameworkElementFactory2.SetValue(FrameworkElement.HeightProperty, 16.0);
		frameworkElementFactory2.SetValue(Border.CornerRadiusProperty, new CornerRadius(8.0));
		frameworkElementFactory2.SetValue(Border.BackgroundProperty, InputBg);
		frameworkElementFactory2.SetValue(Border.BorderBrushProperty, InputBorder);
		frameworkElementFactory2.SetValue(Border.BorderThicknessProperty, new Thickness(1.0));
		frameworkElementFactory2.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
		FrameworkElementFactory frameworkElementFactory3 = new FrameworkElementFactory(typeof(Ellipse));
		frameworkElementFactory3.Name = "dot";
		frameworkElementFactory3.SetValue(FrameworkElement.WidthProperty, 8.0);
		frameworkElementFactory3.SetValue(FrameworkElement.HeightProperty, 8.0);
		frameworkElementFactory3.SetValue(Shape.FillProperty, Sky);
		frameworkElementFactory3.SetValue(FrameworkElement.HorizontalAlignmentProperty, HorizontalAlignment.Center);
		frameworkElementFactory3.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
		frameworkElementFactory3.SetValue(UIElement.VisibilityProperty, Visibility.Collapsed);
		frameworkElementFactory2.AppendChild(frameworkElementFactory3);
		frameworkElementFactory.AppendChild(frameworkElementFactory2);
		FrameworkElementFactory frameworkElementFactory4 = new FrameworkElementFactory(typeof(ContentPresenter));
		frameworkElementFactory4.SetValue(FrameworkElement.MarginProperty, new Thickness(8.0, 0.0, 0.0, 0.0));
		frameworkElementFactory4.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
		frameworkElementFactory.AppendChild(frameworkElementFactory4);
		ControlTemplate controlTemplate = new ControlTemplate(typeof(RadioButton))
		{
			VisualTree = frameworkElementFactory
		};
		Trigger trigger = new Trigger
		{
			Property = ToggleButton.IsCheckedProperty,
			Value = true
		};
		trigger.Setters.Add(new Setter(UIElement.VisibilityProperty, Visibility.Visible, "dot"));
		trigger.Setters.Add(new Setter(Border.BorderBrushProperty, Light, "ring"));
		controlTemplate.Triggers.Add(trigger);
		Trigger trigger2 = new Trigger
		{
			Property = UIElement.IsMouseOverProperty,
			Value = true
		};
		trigger2.Setters.Add(new Setter(Border.BorderBrushProperty, Light, "ring"));
		controlTemplate.Triggers.Add(trigger2);
		Trigger trigger3 = new Trigger
		{
			Property = UIElement.IsEnabledProperty,
			Value = false
		};
		trigger3.Setters.Add(new Setter(UIElement.OpacityProperty, 0.45));
		controlTemplate.Triggers.Add(trigger3);
		r.Template = controlTemplate;
	}

	public static void StyleSlider(Slider s)
	{
		s.Cursor = Cursors.Hand;
		s.Height = 26.0;
		try
		{
			if (XamlReader.Parse(SliderXaml()) is ControlTemplate template)
			{
				s.Template = template;
			}
		}
		catch (Exception)
		{
		}
	}

	private static string SliderXaml()
	{
		return string.Format(CultureInfo.InvariantCulture, "<ControlTemplate xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation'\n                 xmlns:x='http://schemas.microsoft.com/winfx/2006/xaml'\n                 TargetType='Slider'>\n  <Grid Margin='14,0,14,0' ClipToBounds='False' Background='Transparent'>\n    <Border Height='8' Margin='-14,0,-14,0'\n            Background='{0}' BorderBrush='{1}' BorderThickness='1'\n            VerticalAlignment='Center' Opacity='0.55'/>\n    <Track x:Name='PART_Track' ClipToBounds='False'>\n      <Track.DecreaseRepeatButton>\n        <RepeatButton Command='Slider.DecreaseLarge' VerticalAlignment='Center'>\n          <RepeatButton.Template>\n            <ControlTemplate TargetType='RepeatButton'>\n              <Border Height='8' Margin='-14,0,0,0' VerticalAlignment='Center' Background='{1}'>\n                <Border.Effect>\n                  <DropShadowEffect Color='{1}' BlurRadius='14' ShadowDepth='0' Opacity='0.85'/>\n                </Border.Effect>\n              </Border>\n            </ControlTemplate>\n          </RepeatButton.Template>\n        </RepeatButton>\n      </Track.DecreaseRepeatButton>\n      <Track.IncreaseRepeatButton>\n        <RepeatButton Command='Slider.IncreaseLarge' VerticalAlignment='Center'>\n          <RepeatButton.Template>\n            <ControlTemplate TargetType='RepeatButton'>\n              <Border Height='8' Background='Transparent'/>\n            </ControlTemplate>\n          </RepeatButton.Template>\n        </RepeatButton>\n      </Track.IncreaseRepeatButton>\n      <Track.Thumb>\n        <Thumb Width='20' Height='20'>\n          <Thumb.Template>\n            <ControlTemplate TargetType='Thumb'>\n              <Grid x:Name='num' Width='20' Height='20' Background='Transparent'\n                    RenderTransformOrigin='0.5,0.5'>\n                <Grid.RenderTransform><ScaleTransform ScaleX='1' ScaleY='1'/></Grid.RenderTransform>\n                <Ellipse Fill='{2}' Stroke='{3}' StrokeThickness='1.6'>\n                  <Ellipse.Effect>\n                    <DropShadowEffect Color='{2}' BlurRadius='12' ShadowDepth='0' Opacity='0.9'/>\n                  </Ellipse.Effect>\n                </Ellipse>\n                <Path x:Name='sao' Data='{5}' Fill='{4}' Stretch='Uniform'\n                      Width='12' Height='11.41'\n                      HorizontalAlignment='Center' VerticalAlignment='Center'/>\n              </Grid>\n              <ControlTemplate.Triggers>\n                <Trigger Property='IsMouseOver' Value='True'>\n                  <Setter TargetName='num' Property='RenderTransform'>\n                    <Setter.Value><ScaleTransform ScaleX='1.15' ScaleY='1.15'/></Setter.Value>\n                  </Setter>\n                </Trigger>\n                <Trigger Property='IsDragging' Value='True'>\n                  <Setter TargetName='sao' Property='Fill' Value='#FFFFFF'/>\n                  <Setter TargetName='num' Property='RenderTransform'>\n                    <Setter.Value><ScaleTransform ScaleX='1.28' ScaleY='1.28'/></Setter.Value>\n                  </Setter>\n                </Trigger>\n              </ControlTemplate.Triggers>\n            </ControlTemplate>\n          </Thumb.Template>\n        </Thumb>\n      </Track.Thumb>\n    </Track>\n  </Grid>\n</ControlTemplate>", Skin.Hex(P.CTrack), "#C4F04E", "#DA251D", "#FFD34E", "#FFFF00", "M 10.00,4.00 L 11.35,8.15 L 15.71,8.15 L 12.18,10.71 L 13.53,14.85 L 10.00,12.29 L 6.47,14.85 L 7.82,10.71 L 4.29,8.15 L 8.65,8.15 Z");
	}

	public static Border Opt(UIElement content)
	{
		Border bd = new Border
		{
			Child = content,
			Background = ChipBg,
			BorderBrush = BorderBr,
			BorderThickness = new Thickness(1.0),
			CornerRadius = new CornerRadius(12.0),
			Padding = new Thickness(7.0, 8.0, 7.0, 7.0),
			Margin = new Thickness(0.0, 0.0, 7.0, 7.0),
			Cursor = Cursors.Hand,
			VerticalAlignment = VerticalAlignment.Top,
			RenderTransform = new TranslateTransform(0.0, 0.0)
		};
		bd.MouseEnter += delegate
		{
			if (!IsOptOn(bd))
			{
				bd.BorderBrush = Light;
			}
			((TranslateTransform)bd.RenderTransform).Y = -2.0;
		};
		bd.MouseLeave += delegate
		{
			if (!IsOptOn(bd))
			{
				bd.BorderBrush = BorderBr;
			}
			((TranslateTransform)bd.RenderTransform).Y = 0.0;
		};
		return bd;
	}

	private static bool IsOptOn(Border bd)
	{
		return bd.Tag is bool && (bool)bd.Tag;
	}

	public static void SetOpt(Border bd, bool on)
	{
		bd.Tag = on;
		bd.BorderBrush = (on ? Sky : BorderBr);
		bd.Background = (on ? SelBg : ChipBg);
		bd.Effect = (on ? new DropShadowEffect
		{
			Color = CLight,
			BlurRadius = 16.0,
			ShadowDepth = 0.0,
			Opacity = 0.4
		} : null);
	}

	public static FrameworkElement Glyph(string branchPath, double height = 44.0)
	{
		Canvas canvas = new Canvas
		{
			Width = 64.0,
			Height = 36.0
		};
		canvas.Children.Add(new Line
		{
			X1 = 4.0,
			Y1 = 30.0,
			X2 = 60.0,
			Y2 = 30.0,
			Stroke = PipeMain,
			StrokeThickness = 5.0,
			StrokeStartLineCap = PenLineCap.Round,
			StrokeEndLineCap = PenLineCap.Round
		});
		canvas.Children.Add(new Path
		{
			Data = Geometry.Parse(branchPath),
			Stroke = Sky,
			StrokeThickness = 4.0,
			StrokeStartLineCap = PenLineCap.Round,
			StrokeEndLineCap = PenLineCap.Round,
			StrokeLineJoin = PenLineJoin.Round
		});
		return new Viewbox
		{
			Child = canvas,
			Height = height,
			Stretch = Stretch.Uniform,
			HorizontalAlignment = HorizontalAlignment.Center
		};
	}
}
