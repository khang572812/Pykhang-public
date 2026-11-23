using System;
using System.Globalization;
using System.Windows.Media;

namespace Pykhang.CadPdf.UI;

// Local palette: no dependency on another add-in's settings or resources.
internal static class Skin
{
    public static int Version => 0;
    public static Color Bg => Color.FromRgb(236, 242, 248);
    public static Color Func => Color.FromRgb(27, 108, 174);
    public static Color Param => Colors.White;
    public static Color Btn => Color.FromRgb(34, 115, 181);
    public static Color Text => Color.FromRgb(17, 37, 59);
    public static Color Mix(Color a, Color b, double t)
    {
        t = Math.Clamp(t, 0, 1);
        return Color.FromRgb((byte)Math.Round(a.R + (b.R-a.R)*t),
            (byte)Math.Round(a.G + (b.G-a.G)*t), (byte)Math.Round(a.B + (b.B-a.B)*t));
    }
    public static Color Lighten(Color c, double t) => Mix(c, Colors.White, t);
    public static Color Deep(Color c, double t) => Lighten(c, t);
    public static Color Lift(Color c, double t) => Mix(c, Colors.Black, t);
    public static Color Alpha(Color c, double a) => Color.FromArgb((byte)Math.Round(Math.Clamp(a, 0, 1)*255), c.R, c.G, c.B);
    public static Color InkOn(Color c) => (0.299*c.R + 0.587*c.G + 0.114*c.B)/255 > 0.55 ? Mix(c, Colors.Black, 0.86) : Colors.White;
    public static string Hex(Color c) => "#" + c.R.ToString("X2", CultureInfo.InvariantCulture) + c.G.ToString("X2", CultureInfo.InvariantCulture) + c.B.ToString("X2", CultureInfo.InvariantCulture);
}
