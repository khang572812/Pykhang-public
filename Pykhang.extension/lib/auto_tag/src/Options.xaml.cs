using System;
using System.Globalization;
using System.Text.Json;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Markup;
using Autodesk.Revit.DB;
using Visibility = System.Windows.Visibility;
using static Autodesk.Revit.DB.BuiltInCategory;

namespace Pykhang.AutoTag;

internal sealed class Options
{
    static readonly (string Label, BuiltInCategory Model, BuiltInCategory Tag)[] Types = {
        ("Ống nước • Pipes", OST_PipeCurves, OST_PipeTags),
        ("Ống gió • Ducts", OST_DuctCurves, OST_DuctTags),
        ("Máng cáp • Cable trays", OST_CableTray, OST_CableTrayTags),
        ("Phụ kiện • Pipe accessories", OST_PipeAccessory, OST_PipeAccessoryTags)
    };
    public BuiltInCategory Target => Types[CategoryBox.SelectedIndex].Model;
    public FamilySymbol Symbol => (FamilySymbol)StyleBox.SelectedValue;
    public bool Linked => SourceBox.SelectedIndex == 1;
    public bool Automatic => Scope.SelectedIndex != 0;
    public bool Region => Scope.SelectedIndex == 2;
    public int Angle => AngleBox.IsEnabled ? AngleBox.SelectedIndex switch { 1 => 45, 2 => 60, 3 => 90, _ => 0 } : 0;
    public bool Editing => ActionBox.SelectedIndex == 1;
    internal Mode PlacementMode => (Mode)LayoutBox.SelectedIndex;
    public double Gap { get; private set; }
    public double Offset { get; private set; }
    public int AxisIndex => Axis.SelectedIndex;
    public bool UseLeader => Leader.IsChecked == true;
    public bool AvoidModel => Avoid.IsChecked == true;
    public bool SkipVertical => Automatic && Vertical.IsChecked == true;
    double minL, maxL, minW, maxW;
    readonly Window window;
    record Settings(int Layout, int Axis, int Angle, double Gap, double Offset, bool Avoid, bool Leader);

    T Control<T>(string name) where T : FrameworkElement => (T)window.FindName(name);
    ComboBox ActionBox => Control<ComboBox>(nameof(ActionBox));
    ComboBox LayoutBox => Control<ComboBox>(nameof(LayoutBox));
    ComboBox Axis => Control<ComboBox>(nameof(Axis));
    ComboBox AngleBox => Control<ComboBox>(nameof(AngleBox));
    ComboBox CategoryBox => Control<ComboBox>(nameof(CategoryBox));
    ComboBox StyleBox => Control<ComboBox>(nameof(StyleBox));
    ComboBox SourceBox => Control<ComboBox>(nameof(SourceBox));
    ComboBox Scope => Control<ComboBox>(nameof(Scope));
    CheckBox Avoid => Control<CheckBox>(nameof(Avoid));
    CheckBox Vertical => Control<CheckBox>(nameof(Vertical));
    CheckBox Leader => Control<CheckBox>(nameof(Leader));
    CheckBox Remember => Control<CheckBox>(nameof(Remember));
    TextBox Spacing => Control<TextBox>(nameof(Spacing));
    TextBox Distance => Control<TextBox>(nameof(Distance));
    TextBlock Error => Control<TextBlock>(nameof(Error));

    public string CaptureLayout() => Remember.IsChecked == true
        ? JsonSerializer.Serialize(new Settings(LayoutBox.SelectedIndex, AxisIndex, AngleBox.SelectedIndex,
            Gap, Offset, AvoidModel, UseLeader))
        : null;

    public bool ShowDialog(IntPtr owner)
    {
        new WindowInteropHelper(window).Owner = owner;
        return window.ShowDialog() == true;
    }

    public Options(Document doc, string savedLayout)
    {
        // Load the assembly's own markup; no pack URI lookup by assembly name after rebuild.
        using var markup = typeof(Options).Assembly.GetManifestResourceStream("Pykhang.AutoTag.Options.xaml");
        window = (Window)XamlReader.Load(markup);
        Control<Button>("ContinueButton").Click += Accept;
        void RefreshFields()
        {
            var newVisibility = Editing ? Visibility.Collapsed : Visibility.Visible;
            Control<FrameworkElement>("NewFields").Visibility = newVisibility;
            Control<FrameworkElement>("FilterFields").Visibility = newVisibility;
            Control<FrameworkElement>("EditHint").Visibility = Editing ? Visibility.Visible : Visibility.Collapsed;
            Axis.IsEnabled = PlacementMode is Mode.Fixed or Mode.Nearby;
            AngleBox.IsEnabled = !Axis.IsEnabled;
            Spacing.IsEnabled = PlacementMode != Mode.Fixed;
            Error.Text = !Editing && Symbol == null ? "Hãy nạp family tag tương ứng vào dự án trước." : "";
        }
        LayoutBox.SelectionChanged += (_, _) => RefreshFields();
        ActionBox.SelectionChanged += (_, _) => RefreshFields();
        CategoryBox.ItemsSource = Types.Select(t => t.Label);
        StyleBox.DisplayMemberPath = "Name";
        StyleBox.SelectedValuePath = "Type";
        CategoryBox.SelectionChanged += (_, _) =>
        {
            var types = new FilteredElementCollector(doc).OfClass(typeof(FamilySymbol))
                .OfCategory(Types[CategoryBox.SelectedIndex].Tag).Cast<FamilySymbol>()
                .Select(s => new { Name = $"{s.FamilyName} : {s.Name}", Type = s })
                .OrderBy(s => s.Name).ToArray();
            StyleBox.ItemsSource = types;
            StyleBox.SelectedIndex = types.Length > 0 ? 0 : -1;
            Control<FrameworkElement>("Limits").IsEnabled = Target != OST_PipeAccessory;
            Error.Text = types.Length == 0 ? "Hãy nạp family tag tương ứng vào dự án trước." : "";
        };
        CategoryBox.SelectedIndex = 0;
        RefreshFields();
        try
        {
            if (string.IsNullOrEmpty(savedLayout)) return;
            var s = JsonSerializer.Deserialize<Settings>(savedLayout);
            if (s is not
                {
                    Layout: >= 0 and <= 5, Axis: >= 0 and <= 2, Angle: >= 0 and <= 3,
                    Gap: >= 0 and <= 1000, Offset: >= 0 and <= 1000
                }) throw new JsonException();
            LayoutBox.SelectedIndex = s.Layout;
            Axis.SelectedIndex = s.Axis;
            AngleBox.SelectedIndex = s.Angle;
            Spacing.Text = s.Gap.ToString("0.###", CultureInfo.InvariantCulture);
            Distance.Text = s.Offset.ToString("0.###", CultureInfo.InvariantCulture);
            Avoid.IsChecked = s.Avoid;
            Leader.IsChecked = s.Leader;
            Remember.IsChecked = true;
        }
        catch (JsonException)
        {
            Error.Text = "Không đọc được bố trí đã lưu. Đang dùng mặc định.";
        }
    }

    static double Read(TextBox box, double? fallback = null)
    {
        var text = box.Text.Trim().Replace(',', '.');
        if (text == "" && fallback.HasValue) return fallback.Value;
        if (double.TryParse(text, NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out var n)
            && double.IsFinite(n)) return n;
        box.Focus();
        throw new FormatException("Nhập số không âm, dùng dấu phẩy hoặc dấu chấm thập phân.");
    }

    void Accept(object sender, RoutedEventArgs args)
    {
        if (!Editing && Symbol == null) { Error.Text = "Cần chọn kiểu tag đã nạp."; return; }
        try
        {
            Offset = Read(Distance);
            Gap = Spacing.IsEnabled ? Read(Spacing) : 0;
            if (Offset > 1000 || Gap > 1000) throw new FormatException("Độ lệch và khe hở tối đa 1.000 mm trên giấy.");
            if (!Editing && Target != OST_PipeAccessory)
            {
                minL = Read(Control<TextBox>("MinL"), 0);
                maxL = Read(Control<TextBox>("MaxL"), double.PositiveInfinity);
                minW = Read(Control<TextBox>("MinW"), 0);
                maxW = Read(Control<TextBox>("MaxW"), double.PositiveInfinity);
                if (minL > maxL || minW > maxW)
                    throw new FormatException("Giới hạn từ phải nhỏ hơn hoặc bằng giới hạn đến.");
            }
            window.DialogResult = true;
        }
        catch (FormatException ex) { Error.Text = ex.Message; }
    }

    public XYZ Anchor(Element e)
    {
        if (e?.Category == null || !Types.Any(t => (long)t.Model == e.Category.Id.Value)) return null;
        if (e.Category.Id.Value == (long)OST_PipeAccessory) return (e.Location as LocationPoint)?.Point;
        if (e.Location is not LocationCurve location) return null;
        if (Editing) return location.Curve.Evaluate(0.5, true);
        var length = UnitUtils.ConvertFromInternalUnits(location.Curve.Length, UnitTypeId.Millimeters);
        var dim = Target switch
        {
            OST_PipeCurves => e.get_Parameter(BuiltInParameter.RBS_PIPE_DIAMETER_PARAM),
            OST_CableTray => e.get_Parameter(BuiltInParameter.RBS_CABLETRAY_WIDTH_PARAM),
            _ => e.get_Parameter(BuiltInParameter.RBS_CURVE_DIAMETER_PARAM) is { HasValue: true } diameter
                ? diameter : e.get_Parameter(BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
        };
        if (dim?.HasValue != true && (minW > 0 || double.IsFinite(maxW))) return null;
        var size = UnitUtils.ConvertFromInternalUnits(dim?.AsDouble() ?? 0, UnitTypeId.Millimeters);
        const double eps = 0.00001;
        return length + eps >= minL && length <= maxL + eps && size + eps >= minW && size <= maxW + eps
            ? location.Curve.Evaluate(0.5, true) : null;
    }
}
