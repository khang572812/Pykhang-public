using System.Windows;
using System.Windows.Controls;

namespace Pykhang.CadPdf.UI;

internal static class Shell
{
    public static UIElement Frame(Window w, string title, string subtitle, UIElement body, params UIElement[] buttons)
        => FrameStatus(w, title, subtitle, body, null, buttons);

    public static UIElement FrameStatus(Window w, string title, string subtitle, UIElement body, UIElement status, params UIElement[] buttons)
    {
        w.Background = Ocean.PanelBg();
        w.FontFamily = Ocean.Font;
        w.FontSize = 12;
        var root = new Grid { Margin = new Thickness(16), Background = Ocean.PanelBg() };
        root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
        root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        root.Children.Add(new TextBlock { Text = "PYKHANG  |  " + title, FontSize = 19,
            FontWeight = FontWeights.SemiBold, Foreground = Ocean.Text, Margin = new Thickness(0,0,0,12) });
        Grid.SetRow(body, 1);
        root.Children.Add(body);
        var footer = new DockPanel { Margin = new Thickness(0,12,0,0), LastChildFill = true };
        var actions = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
        foreach (var b in buttons) actions.Children.Add(b);
        DockPanel.SetDock(actions, Dock.Right);
        footer.Children.Add(actions);
        if (status != null) footer.Children.Add(status);
        Grid.SetRow(footer, 2);
        root.Children.Add(footer);
        return root;
    }
}
