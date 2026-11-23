using System;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Shapes;
using System.Windows.Threading;

namespace Pykhang.CadPdf.UI;

internal sealed class ExportProgress : Window
{
	private bool _finished;
	protected override void OnClosing(System.ComponentModel.CancelEventArgs e)
	{
		if (!_finished) e.Cancel = true;
		base.OnClosing(e);
	}
	public void Finish() { _finished = true; Close(); }
	private readonly TextBlock _phase;

	private readonly TextBlock _label;

	private readonly Rectangle _bar;

	private readonly Border _track;

	public ExportProgress(string title)
	{
		base.Width = 520.0;
		base.SizeToContent = SizeToContent.Height;
		base.WindowStartupLocation = WindowStartupLocation.CenterScreen;
		base.ShowInTaskbar = false;
		base.ResizeMode = ResizeMode.NoResize;
		base.Topmost = true;
		_phase = new TextBlock
		{
			Foreground = Ocean.Text,
			FontSize = 13.0,
			Margin = new Thickness(0.0, 0.0, 0.0, 6.0)
		};
		_label = new TextBlock
		{
			Foreground = Ocean.Muted,
			FontSize = 11.5,
			TextTrimming = TextTrimming.CharacterEllipsis,
			Margin = new Thickness(0.0, 8.0, 0.0, 0.0)
		};
		_bar = new Rectangle
		{
			Height = 8.0,
			RadiusX = 4.0,
			RadiusY = 4.0,
			HorizontalAlignment = HorizontalAlignment.Left,
			Width = 0.0,
			Fill = Ocean.Light
		};
		_track = new Border
		{
			Height = 8.0,
			CornerRadius = new CornerRadius(4.0),
			Background = Ocean.InputBg,
			BorderBrush = Ocean.InputBorder,
			BorderThickness = new Thickness(1.0),
			Child = _bar
		};
		StackPanel stackPanel = new StackPanel
		{
			Margin = new Thickness(4.0)
		};
		stackPanel.Children.Add(_phase);
		stackPanel.Children.Add(_track);
		stackPanel.Children.Add(_label);
		base.Content = Shell.Frame(this, title, "ĐANG XỬ LÝ", stackPanel);
	}

	public void Set(string phase, int i, int n, string label)
	{
		_phase.Text = phase + "  ·  " + i + " / " + n;
		_label.Text = label ?? string.Empty;
		double num = Math.Max(0.0, _track.ActualWidth - 2.0);
		_bar.Width = ((n > 0) ? (num * Math.Min(1.0, (double)i / (double)n)) : 0.0);
		Pump();
	}

	public static void Pump()
	{
		//IL_0001: Unknown result type (might be due to invalid IL or missing references)
		//IL_0007: Expected O, but got Unknown
		DispatcherFrame val = new DispatcherFrame();
		Dispatcher.CurrentDispatcher.BeginInvoke((DispatcherPriority)4, (Delegate)(SendOrPostCallback)delegate(object o)
		{
			//IL_0001: Unknown result type (might be due to invalid IL or missing references)
			((DispatcherFrame)o).Continue = false;
		}, (object)val);
		Dispatcher.PushFrame(val);
	}
}
