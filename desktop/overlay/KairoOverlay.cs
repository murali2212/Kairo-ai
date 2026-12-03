// Kairo Overlay: draws what Kairo shows you directly on the screen: arrows, circles,
// highlights, labels, numbered steps, charts and diagrams.
// A transparent window over every monitor that never takes the mouse or the keyboard.
// It connects to the running Kairo (ws://127.0.0.1:<port>/ws) and listens for "ui.draw".
// Built with the compiler that comes with Windows (see build.cmd). C# 5 syntax on purpose.
//
//   KairoOverlay.exe              run (hidden until Kairo draws something)
//   KairoOverlay.exe --exit       close the running copy
//   KairoOverlay.exe --selftest out.png   render every drawing type and check the pixels
using System;
using System.Collections;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.Globalization;
using System.IO;
using System.Net.WebSockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace KairoOverlay
{
    // ---------- One drawing instruction (the JSON form of Kairo's DrawCommand) ----------
    public sealed class Cmd
    {
        public string Id = "", Kind = "", Label = "", Color = "#7c5cff";
        public double[] Pts = new double[0];
        public double Width = 4;
        public int TtlMs;
        public Dictionary<string, object> Data = new Dictionary<string, object>();
        public double Born; // seconds, set when it appears

        public double X1 { get { return Pts.Length > 0 ? Pts[0] : 0; } }
        public double Y1 { get { return Pts.Length > 1 ? Pts[1] : 0; } }
        public double X2 { get { return Pts.Length > 2 ? Pts[2] : X1; } }
        public double Y2 { get { return Pts.Length > 3 ? Pts[3] : Y1; } }

        public static double Num(object o, double fallback)
        {
            try
            {
                if (o == null || o is string) return o is string ? double.Parse((string)o, CultureInfo.InvariantCulture) : fallback;
                double v = Convert.ToDouble(o, CultureInfo.InvariantCulture);
                return double.IsNaN(v) || double.IsInfinity(v) ? fallback : v;
            }
            catch (Exception) { return fallback; }
        }

        public static string Str(object o) { return o == null ? "" : Convert.ToString(o, CultureInfo.InvariantCulture); }

        public static List<object> List(object o)
        {
            var list = new List<object>();
            var seq = o as IEnumerable;
            if (seq != null && !(o is string)) foreach (object x in seq) list.Add(x);
            return list;
        }

        public static Dictionary<string, object> Dict(object o) { return o as Dictionary<string, object> ?? new Dictionary<string, object>(); }

        public static Cmd FromJson(Dictionary<string, object> d)
        {
            var c = new Cmd();
            c.Id = Str(d.ContainsKey("id") ? d["id"] : "");
            c.Kind = Str(d.ContainsKey("kind") ? d["kind"] : "").ToLowerInvariant();
            c.Label = Str(d.ContainsKey("label") ? d["label"] : "");
            string color = Str(d.ContainsKey("color") ? d["color"] : "");
            if (color.Length > 0) c.Color = color;
            c.Width = Math.Max(1, Math.Min(24, Num(d.ContainsKey("width") ? d["width"] : null, 4)));
            c.TtlMs = (int)Math.Max(0, Math.Min(3600000, Num(d.ContainsKey("ttl_ms") ? d["ttl_ms"] : null, 0)));
            var pts = new List<double>();
            foreach (object p in List(d.ContainsKey("points") ? d["points"] : null))
            {
                double v = Num(p, double.NaN);
                if (double.IsNaN(v)) continue;
                pts.Add(Math.Max(-100000, Math.Min(100000, v)));
                if (pts.Count >= 4000) break; // sanity cap
            }
            c.Pts = pts.ToArray();
            c.Data = Dict(d.ContainsKey("data") ? d["data"] : null);
            return c;
        }
    }

    // ---------- What is on screen right now ----------
    public sealed class Scene
    {
        public const int MaxCommands = 300;
        public readonly List<Cmd> Items = new List<Cmd>();

        public void Apply(List<Cmd> cmds, bool replace, double now)
        {
            if (replace) Items.Clear();
            foreach (Cmd c in cmds)
            {
                if (c.Kind == "clear")
                {
                    List<object> ids = Cmd.List(c.Data.ContainsKey("ids") ? c.Data["ids"] : null);
                    if (ids.Count == 0) { Items.Clear(); continue; }
                    var drop = new HashSet<string>();
                    foreach (object id in ids) drop.Add(Cmd.Str(id));
                    Items.RemoveAll(delegate(Cmd x) { return drop.Contains(x.Id); });
                    continue;
                }
                c.Born = now;
                Items.RemoveAll(delegate(Cmd x) { return c.Id.Length > 0 && x.Id == c.Id; }); // same id replaces
                Items.Add(c);
            }
            if (Items.Count > MaxCommands) Items.RemoveRange(0, Items.Count - MaxCommands);
        }

        public bool Expire(double now)
        {
            return Items.RemoveAll(delegate(Cmd c) { return c.TtlMs > 0 && now - c.Born > c.TtlMs / 1000.0; }) > 0;
        }

        // True while something still moves (draw-in animation, pulsing highlight).
        public bool Animating(double now)
        {
            foreach (Cmd c in Items)
            {
                if (now - c.Born < 0.4) return true;
                if (c.Kind == "highlight" || c.Kind == "step") return true;
                if (c.TtlMs > 0) return true;
            }
            return false;
        }
    }

    // ---------- Drawing ----------
    public static class Painter
    {
        static readonly string[] Palette = { "", "#22c55e", "#f59e0b", "#ef4444", "#06b6d4", "#a855f7", "#ec4899" };

        public static Color Parse(string hex, int alpha)
        {
            try
            {
                string h = (hex ?? "").Trim().TrimStart('#');
                if (h.Length == 3) h = "" + h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
                if (h.Length == 8) h = h.Substring(0, 6);
                if (h.Length == 6)
                    return Color.FromArgb(alpha, Convert.ToInt32(h.Substring(0, 2), 16), Convert.ToInt32(h.Substring(2, 2), 16), Convert.ToInt32(h.Substring(4, 2), 16));
            }
            catch (Exception) { }
            return Color.FromArgb(alpha, 124, 92, 255);
        }

        static Color Series(int i, string baseColor, int alpha)
        {
            return i == 0 || i >= Palette.Length ? Parse(baseColor, alpha) : Parse(Palette[i], alpha);
        }

        static double Ease(double t) { t = Math.Max(0, Math.Min(1, t)); return 1 - Math.Pow(1 - t, 3); }

        static GraphicsPath Round(RectangleF r, float radius)
        {
            var p = new GraphicsPath();
            float d = Math.Min(radius * 2, Math.Min(r.Width, r.Height));
            if (d <= 0.5f) { p.AddRectangle(r); return p; }
            p.AddArc(r.X, r.Y, d, d, 180, 90);
            p.AddArc(r.Right - d, r.Y, d, d, 270, 90);
            p.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
            p.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
            p.CloseFigure();
            return p;
        }

        static RectangleF RectOf(Cmd c)
        {
            float x1 = (float)Math.Min(c.X1, c.X2), y1 = (float)Math.Min(c.Y1, c.Y2);
            return new RectangleF(x1, y1, (float)Math.Abs(c.X2 - c.X1), (float)Math.Abs(c.Y2 - c.Y1));
        }

        static void Text(Graphics g, string s, float size, FontStyle style, Color color, RectangleF box, StringAlignment h, StringAlignment v)
        {
            if (string.IsNullOrEmpty(s) || box.Width < 2 || box.Height < 2) return;
            using (var font = new Font("Segoe UI", size, style, GraphicsUnit.Pixel))
            using (var brush = new SolidBrush(color))
            using (var fmt = new StringFormat(StringFormat.GenericTypographic))
            {
                fmt.Alignment = h;
                fmt.LineAlignment = v;
                fmt.Trimming = StringTrimming.EllipsisWord;
                g.DrawString(s, font, brush, box, fmt);
            }
        }

        static SizeF Measure(Graphics g, string s, float size, FontStyle style)
        {
            using (var font = new Font("Segoe UI", size, style, GraphicsUnit.Pixel))
                return g.MeasureString(s, font, 4000, StringFormat.GenericTypographic);
        }

        public static void Render(Graphics g, List<Cmd> cmds, double now)
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = TextRenderingHint.AntiAlias;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            foreach (Cmd c in cmds)
            {
                double p = Ease((now - c.Born) / 0.3);
                try
                {
                    switch (c.Kind)
                    {
                        case "arrow": Arrow(g, c, p); break;
                        case "circle": CircleCmd(g, c, p); break;
                        case "box": BoxCmd(g, c, p); break;
                        case "highlight": Highlight(g, c, p, now); break;
                        case "text": Chip(g, c, p); break;
                        case "path": PathCmd(g, c, p); break;
                        case "step": Step(g, c, p, now); break;
                        case "chart": Chart(g, c, p); break;
                        case "diagram": Diagram(g, c, p); break;
                    }
                }
                catch (Exception) { } // one bad command never blanks the others
            }
        }

        static void Arrow(Graphics g, Cmd c, double p)
        {
            float w = (float)c.Width;
            float x1 = (float)c.X1, y1 = (float)c.Y1;
            float x2 = (float)(c.X1 + (c.X2 - c.X1) * p), y2 = (float)(c.Y1 + (c.Y2 - c.Y1) * p);
            double len = Math.Sqrt((x2 - x1) * (x2 - x1) + (y2 - y1) * (y2 - y1));
            if (len < 1) return;
            double ux = (x2 - x1) / len, uy = (y2 - y1) / len;
            float head = (float)Math.Min(len * 0.6, w * 3.2 + 10);
            using (var pen = new Pen(Parse(c.Color, 255), w))
            using (var brush = new SolidBrush(Parse(c.Color, 255)))
            using (var shadow = new Pen(Color.FromArgb(90, 0, 0, 0), w + 3))
            {
                pen.StartCap = LineCap.Round;
                shadow.StartCap = LineCap.Round;
                float bx = (float)(x2 - ux * head * 0.8), by = (float)(y2 - uy * head * 0.8);
                g.DrawLine(shadow, x1, y1, bx, by);
                g.DrawLine(pen, x1, y1, bx, by);
                var tri = new[]
                {
                    new PointF(x2, y2),
                    new PointF((float)(x2 - ux * head - uy * head * 0.5), (float)(y2 - uy * head + ux * head * 0.5)),
                    new PointF((float)(x2 - ux * head + uy * head * 0.5), (float)(y2 - uy * head - ux * head * 0.5))
                };
                g.FillPolygon(brush, tri);
            }
            if (c.Label.Length > 0 && p > 0.6)
            {
                SizeF s = Measure(g, c.Label, 15, FontStyle.Bold);
                var box = new RectangleF((float)c.X1 - s.Width / 2 - 8, (float)c.Y1 - s.Height - 14, s.Width + 16, s.Height + 8);
                using (GraphicsPath path = Round(box, 8))
                using (var back = new SolidBrush(Color.FromArgb(235, 24, 20, 38)))
                    g.FillPath(back, path);
                Text(g, c.Label, 15, FontStyle.Bold, Color.White, box, StringAlignment.Center, StringAlignment.Center);
            }
        }

        static void CircleCmd(Graphics g, Cmd c, double p)
        {
            RectangleF r = RectOf(c);
            if (r.Width < 2 || r.Height < 2) return;
            using (var pen = new Pen(Parse(c.Color, 255), (float)c.Width))
            {
                pen.StartCap = pen.EndCap = LineCap.Round;
                if (p >= 0.999) g.DrawEllipse(pen, r);
                else g.DrawArc(pen, r, -90, (float)(360 * p));
            }
        }

        static void BoxCmd(Graphics g, Cmd c, double p)
        {
            RectangleF r = RectOf(c);
            if (r.Width < 2 || r.Height < 2) return;
            using (GraphicsPath path = Round(r, 6))
            using (var pen = new Pen(Parse(c.Color, (int)(255 * p)), (float)c.Width))
                g.DrawPath(pen, path);
        }

        static void Highlight(Graphics g, Cmd c, double p, double now)
        {
            RectangleF r = RectOf(c);
            if (r.Width < 2 || r.Height < 2) return;
            double pulse = 0.5 + 0.5 * Math.Sin(now * 4.0);
            int fill = (int)((60 + 45 * pulse) * p);
            using (GraphicsPath path = Round(r, 6))
            using (var brush = new SolidBrush(Parse(c.Color, fill)))
            using (var pen = new Pen(Parse(c.Color, (int)(230 * p)), (float)Math.Max(2, c.Width)))
            {
                g.FillPath(brush, path);
                g.DrawPath(pen, path);
            }
        }

        static void Chip(Graphics g, Cmd c, double p)
        {
            RectangleF r = RectOf(c);
            if (c.Label.Length == 0) return;
            if (r.Width < 4 || r.Height < 4) r = new RectangleF((float)c.X1, (float)c.Y1, 200, 34);
            using (GraphicsPath path = Round(r, 9))
            using (var back = new SolidBrush(Color.FromArgb((int)(235 * p), 24, 20, 38)))
            using (var edge = new Pen(Parse(c.Color, (int)(255 * p)), 2))
            {
                g.FillPath(back, path);
                g.DrawPath(edge, path);
            }
            float size = (float)Math.Max(11, Math.Min(22, r.Height * 0.5));
            Text(g, c.Label, size, FontStyle.Bold, Color.FromArgb((int)(255 * p), 255, 255, 255),
                RectangleF.Inflate(r, -6, -2), StringAlignment.Center, StringAlignment.Center);
        }

        static void PathCmd(Graphics g, Cmd c, double p)
        {
            int n = c.Pts.Length / 2;
            if (n < 2) return;
            int shown = Math.Max(2, (int)Math.Ceiling(n * p));
            var pts = new PointF[shown];
            for (int i = 0; i < shown; i++) pts[i] = new PointF((float)c.Pts[i * 2], (float)c.Pts[i * 2 + 1]);
            using (var pen = new Pen(Parse(c.Color, 255), (float)c.Width))
            {
                pen.StartCap = pen.EndCap = LineCap.Round;
                pen.LineJoin = LineJoin.Round;
                g.DrawLines(pen, pts);
            }
        }

        static void Step(Graphics g, Cmd c, double p, double now)
        {
            RectangleF r = RectOf(c);
            if (r.Width < 60 || r.Height < 30) r = new RectangleF((float)c.X1, (float)c.Y1, 280, 90);
            string text = Cmd.Str(c.Data.ContainsKey("text") ? c.Data["text"] : "");
            int index = (int)Cmd.Num(c.Data.ContainsKey("index") ? c.Data["index"] : null, 1);
            int total = (int)Cmd.Num(c.Data.ContainsKey("total") ? c.Data["total"] : null, 1);
            int a = (int)(240 * p);
            using (GraphicsPath path = Round(r, 12))
            using (var back = new SolidBrush(Color.FromArgb(a, 24, 20, 38)))
            using (var edge = new Pen(Parse(c.Color, (int)(255 * p)), 2.5f))
            {
                g.FillPath(back, path);
                g.DrawPath(edge, path);
            }
            float d = 30;
            var badge = new RectangleF(r.X + 12, r.Y + 12, d, d);
            using (var fill = new SolidBrush(Parse(c.Color, (int)(255 * p))))
                g.FillEllipse(fill, badge);
            Text(g, index.ToString(CultureInfo.InvariantCulture), 17, FontStyle.Bold, Color.White, badge, StringAlignment.Center, StringAlignment.Center);
            if (total > 1)
                Text(g, "Step " + index + " of " + total, 12, FontStyle.Regular, Color.FromArgb((int)(190 * p), 255, 255, 255),
                    new RectangleF(r.X + 52, r.Y + 8, r.Width - 64, 18), StringAlignment.Near, StringAlignment.Center);
            Text(g, text, 16, FontStyle.Regular, Color.FromArgb((int)(255 * p), 255, 255, 255),
                new RectangleF(r.X + 52, r.Y + 26, r.Width - 64, r.Height - 34), StringAlignment.Near, StringAlignment.Near);
        }

        // ----- charts -----
        static void Panel(Graphics g, RectangleF r, double p, string title)
        {
            using (GraphicsPath path = Round(r, 12))
            using (var back = new SolidBrush(Color.FromArgb((int)(240 * p), 24, 20, 38)))
            using (var edge = new Pen(Color.FromArgb((int)(120 * p), 255, 255, 255), 1.5f))
            {
                g.FillPath(back, path);
                g.DrawPath(edge, path);
            }
            if (title.Length > 0)
                Text(g, title, 17, FontStyle.Bold, Color.FromArgb((int)(255 * p), 255, 255, 255),
                    new RectangleF(r.X + 14, r.Y + 8, r.Width - 28, 26), StringAlignment.Near, StringAlignment.Center);
        }

        static void Chart(Graphics g, Cmd c, double p)
        {
            RectangleF r = RectOf(c);
            if (r.Width < 120 || r.Height < 100) return;
            string type = Cmd.Str(c.Data.ContainsKey("type") ? c.Data["type"] : "bar").ToLowerInvariant();
            string title = Cmd.Str(c.Data.ContainsKey("title") ? c.Data["title"] : "");
            var labels = Cmd.List(c.Data.ContainsKey("labels") ? c.Data["labels"] : null);
            var series = new List<List<double>>();
            var names = new List<string>();
            foreach (object s in Cmd.List(c.Data.ContainsKey("series") ? c.Data["series"] : null))
            {
                var vals = new List<double>();
                Dictionary<string, object> sd = s as Dictionary<string, object>;
                foreach (object v in Cmd.List(sd != null && sd.ContainsKey("values") ? sd["values"] : s)) vals.Add(Cmd.Num(v, 0));
                series.Add(vals);
                names.Add(sd != null && sd.ContainsKey("name") ? Cmd.Str(sd["name"]) : "");
            }
            if (series.Count == 0 || labels.Count == 0) return;
            Panel(g, r, p, title);
            float top = title.Length > 0 ? 42 : 16;
            var area = new RectangleF(r.X + 48, r.Y + top, r.Width - 66, r.Height - top - 34);
            if (type == "pie") { Pie(g, c, r, area, labels, series[0], p); return; }

            double max = 0;
            foreach (List<double> s in series) foreach (double v in s) max = Math.Max(max, v);
            if (max <= 0) max = 1;
            using (var grid = new Pen(Color.FromArgb((int)(70 * p), 255, 255, 255), 1))
            {
                for (int i = 0; i <= 3; i++)
                {
                    float y = area.Bottom - area.Height * i / 3f;
                    g.DrawLine(grid, area.X, y, area.Right, y);
                    Text(g, (max * i / 3).ToString("0.##", CultureInfo.InvariantCulture), 11, FontStyle.Regular, Color.FromArgb((int)(190 * p), 255, 255, 255),
                        new RectangleF(r.X + 4, y - 8, 42, 16), StringAlignment.Far, StringAlignment.Center);
                }
            }
            int n = labels.Count;
            float slot = area.Width / n;
            for (int i = 0; i < n; i++)
                Text(g, Cmd.Str(labels[i]), 12, FontStyle.Regular, Color.FromArgb((int)(220 * p), 255, 255, 255),
                    new RectangleF(area.X + slot * i, area.Bottom + 6, slot, 20), StringAlignment.Center, StringAlignment.Near);
            if (type == "line")
            {
                for (int s = 0; s < series.Count; s++)
                {
                    var pts = new List<PointF>();
                    for (int i = 0; i < n && i < series[s].Count; i++)
                        pts.Add(new PointF(area.X + slot * (i + 0.5f), (float)(area.Bottom - area.Height * (series[s][i] / max) * p)));
                    using (var pen = new Pen(Series(s, c.Color, 255), 3f))
                    using (var dot = new SolidBrush(Series(s, c.Color, 255)))
                    {
                        pen.LineJoin = LineJoin.Round;
                        if (pts.Count > 1) g.DrawLines(pen, pts.ToArray());
                        foreach (PointF pt in pts) g.FillEllipse(dot, pt.X - 4, pt.Y - 4, 8, 8);
                    }
                }
            }
            else
            {
                int ns = series.Count;
                float bw = Math.Max(4, slot * 0.7f / ns);
                for (int s = 0; s < ns; s++)
                    for (int i = 0; i < n && i < series[s].Count; i++)
                    {
                        float h = (float)(area.Height * (series[s][i] / max) * p);
                        float x = area.X + slot * i + (slot - bw * ns) / 2 + bw * s;
                        using (var brush = new SolidBrush(Series(s, c.Color, 255)))
                            g.FillRectangle(brush, x, area.Bottom - h, bw - 2, h);
                        if (p > 0.9)
                            Text(g, series[s][i].ToString("0.##", CultureInfo.InvariantCulture), 11, FontStyle.Bold, Color.White,
                                new RectangleF(x - 10, area.Bottom - h - 18, bw + 18, 16), StringAlignment.Center, StringAlignment.Far);
                    }
            }
            if (series.Count > 1)
                for (int s = 0; s < series.Count; s++)
                {
                    var chip = new RectangleF(r.Right - 110, r.Y + 10 + s * 18, 100, 16);
                    using (var brush = new SolidBrush(Series(s, c.Color, 255))) g.FillRectangle(brush, chip.X, chip.Y + 4, 10, 10);
                    Text(g, names[s], 12, FontStyle.Regular, Color.White, new RectangleF(chip.X + 14, chip.Y, 86, 16), StringAlignment.Near, StringAlignment.Center);
                }
        }

        static void Pie(Graphics g, Cmd c, RectangleF r, RectangleF area, List<object> labels, List<double> values, double p)
        {
            double total = 0;
            foreach (double v in values) total += Math.Max(0, v);
            if (total <= 0) return;
            float d = Math.Min(area.Height + 20, area.Width * 0.55f);
            var disk = new RectangleF(area.X, area.Y + (area.Height - d) / 2 + 10, d, d);
            float start = -90;
            for (int i = 0; i < values.Count; i++)
            {
                float sweep = (float)(360 * Math.Max(0, values[i]) / total * p);
                using (var brush = new SolidBrush(Series(i, c.Color, 255)))
                    g.FillPie(brush, disk.X, disk.Y, disk.Width, disk.Height, start, sweep);
                start += sweep;
                if (p > 0.6)
                {
                    float ly = disk.Y + 6 + i * 22;
                    using (var brush = new SolidBrush(Series(i, c.Color, 255)))
                        g.FillRectangle(brush, disk.Right + 18, ly + 3, 12, 12);
                    string name = i < labels.Count ? Cmd.Str(labels[i]) : "";
                    Text(g, name + "  " + Math.Round(values[i] / total * 100, 1).ToString(CultureInfo.InvariantCulture) + "%", 13, FontStyle.Regular, Color.White,
                        new RectangleF(disk.Right + 36, ly, r.Right - disk.Right - 44, 20), StringAlignment.Near, StringAlignment.Center);
                }
            }
        }

        // ----- diagram: boxes joined by arrows -----
        static void Diagram(Graphics g, Cmd c, double p)
        {
            var nodes = Cmd.List(c.Data.ContainsKey("nodes") ? c.Data["nodes"] : null);
            var edges = Cmd.List(c.Data.ContainsKey("edges") ? c.Data["edges"] : null);
            var boxes = new Dictionary<string, RectangleF>();
            foreach (object o in nodes)
            {
                Dictionary<string, object> n = Cmd.Dict(o);
                string id = Cmd.Str(n.ContainsKey("id") ? n["id"] : ""), label = Cmd.Str(n.ContainsKey("label") ? n["label"] : id);
                if (id.Length == 0) continue;
                SizeF s = Measure(g, label, 15, FontStyle.Bold);
                float w = Math.Max(90, s.Width + 28), h = Math.Max(40, s.Height + 18);
                float cx = (float)Cmd.Num(n.ContainsKey("x") ? n["x"] : null, c.X1), cy = (float)Cmd.Num(n.ContainsKey("y") ? n["y"] : null, c.Y1);
                boxes[id] = new RectangleF(cx - w / 2, cy - h / 2, w, h);
            }
            using (var pen = new Pen(Color.FromArgb((int)(255 * p), 220, 220, 235), 2.5f))
            using (var tip = new SolidBrush(Color.FromArgb((int)(255 * p), 220, 220, 235)))
                foreach (object o in edges)
                {
                    Dictionary<string, object> e = Cmd.Dict(o);
                    string from = Cmd.Str(e.ContainsKey("from") ? e["from"] : ""), to = Cmd.Str(e.ContainsKey("to") ? e["to"] : "");
                    if (!boxes.ContainsKey(from) || !boxes.ContainsKey(to)) continue;
                    PointF a = Edge(boxes[from], boxes[to]), b = Edge(boxes[to], boxes[from]);
                    double len = Math.Sqrt((b.X - a.X) * (b.X - a.X) + (b.Y - a.Y) * (b.Y - a.Y));
                    if (len < 2) continue;
                    double ux = (b.X - a.X) / len, uy = (b.Y - a.Y) / len;
                    g.DrawLine(pen, a.X, a.Y, (float)(b.X - ux * 9), (float)(b.Y - uy * 9));
                    g.FillPolygon(tip, new[]
                    {
                        b,
                        new PointF((float)(b.X - ux * 14 - uy * 7), (float)(b.Y - uy * 14 + ux * 7)),
                        new PointF((float)(b.X - ux * 14 + uy * 7), (float)(b.Y - uy * 14 - ux * 7))
                    });
                    string label = Cmd.Str(e.ContainsKey("label") ? e["label"] : "");
                    if (label.Length > 0)
                        Text(g, label, 12, FontStyle.Regular, Color.FromArgb((int)(255 * p), 255, 255, 255),
                            new RectangleF((a.X + b.X) / 2 - 60, (a.Y + b.Y) / 2 - 22, 120, 18), StringAlignment.Center, StringAlignment.Center);
                }
            foreach (object o in nodes)
            {
                Dictionary<string, object> n = Cmd.Dict(o);
                string id = Cmd.Str(n.ContainsKey("id") ? n["id"] : "");
                if (!boxes.ContainsKey(id)) continue;
                RectangleF r = boxes[id];
                using (GraphicsPath path = Round(r, 10))
                using (var back = new SolidBrush(Color.FromArgb((int)(240 * p), 24, 20, 38)))
                using (var edge = new Pen(Parse(c.Color, (int)(255 * p)), 2.5f))
                {
                    g.FillPath(back, path);
                    g.DrawPath(edge, path);
                }
                Text(g, Cmd.Str(n.ContainsKey("label") ? n["label"] : id), 15, FontStyle.Bold, Color.FromArgb((int)(255 * p), 255, 255, 255), r, StringAlignment.Center, StringAlignment.Center);
            }
        }

        // Where the line from the middle of box a towards box b leaves box a.
        static PointF Edge(RectangleF a, RectangleF b)
        {
            float ax = a.X + a.Width / 2, ay = a.Y + a.Height / 2, bx = b.X + b.Width / 2, by = b.Y + b.Height / 2;
            float dx = bx - ax, dy = by - ay;
            if (Math.Abs(dx) < 0.001f && Math.Abs(dy) < 0.001f) return new PointF(ax, ay);
            float sx = Math.Abs(dx) < 0.001f ? float.MaxValue : (a.Width / 2) / Math.Abs(dx);
            float sy = Math.Abs(dy) < 0.001f ? float.MaxValue : (a.Height / 2) / Math.Abs(dy);
            float s = Math.Min(sx, sy);
            return new PointF(ax + dx * s, ay + dy * s);
        }
    }

    // ---------- The transparent, click-through window over every monitor ----------
    public sealed class OverlayWindow : Form
    {
        [StructLayout(LayoutKind.Sequential)] struct PointI { public int X, Y; }
        [StructLayout(LayoutKind.Sequential, Pack = 1)] struct BlendFunction { public byte Op, Flags, Alpha, Format; }
        [StructLayout(LayoutKind.Sequential)]
        struct BitmapInfo
        {
            public int Size, Width, Height;
            public short Planes, Bits;
            public int Compression, ImageSize, XPels, YPels, Used, Important, Colors;
        }
        [DllImport("user32.dll")] static extern bool UpdateLayeredWindow(IntPtr w, IntPtr screen, ref PointI to, ref PointI size, IntPtr dc, ref PointI from, int key, ref BlendFunction blend, int flags);
        [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr w, IntPtr after, int x, int y, int cx, int cy, uint flags);
        [DllImport("gdi32.dll")] static extern IntPtr CreateCompatibleDC(IntPtr dc);
        [DllImport("gdi32.dll")] static extern bool DeleteDC(IntPtr dc);
        [DllImport("gdi32.dll")] static extern IntPtr SelectObject(IntPtr dc, IntPtr item);
        [DllImport("gdi32.dll")] static extern bool DeleteObject(IntPtr item);
        [DllImport("gdi32.dll")] static extern IntPtr CreateDIBSection(IntPtr dc, ref BitmapInfo info, uint usage, out IntPtr bits, IntPtr section, uint offset);

        readonly Scene scene = new Scene();
        readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
        readonly System.Diagnostics.Stopwatch clock = System.Diagnostics.Stopwatch.StartNew();
        Rectangle screenBounds;
        IntPtr dc, dib, oldBitmap, bits;
        Bitmap canvas;
        bool shown;

        public OverlayWindow()
        {
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            StartPosition = FormStartPosition.Manual;
            timer.Interval = 33;
            timer.Tick += delegate { Frame(); };
        }

        double Now { get { return clock.Elapsed.TotalSeconds; } }

        protected override bool ShowWithoutActivation { get { return true; } }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams p = base.CreateParams;
                // layered | click-through | not in Alt+Tab | never takes focus | always on top
                p.ExStyle |= 0x80000 | 0x20 | 0x80 | 0x8000000 | 0x8;
                return p;
            }
        }

        void MakeCanvas()
        {
            Release();
            screenBounds = SystemInformation.VirtualScreen;
            var info = new BitmapInfo();
            info.Size = 40;
            info.Width = screenBounds.Width;
            info.Height = -screenBounds.Height; // top row first
            info.Planes = 1;
            info.Bits = 32;
            dc = CreateCompatibleDC(IntPtr.Zero);
            dib = CreateDIBSection(dc, ref info, 0, out bits, IntPtr.Zero, 0);
            if (dc == IntPtr.Zero || dib == IntPtr.Zero) throw new InvalidOperationException("Windows could not create the overlay picture.");
            oldBitmap = SelectObject(dc, dib);
            canvas = new Bitmap(screenBounds.Width, screenBounds.Height, screenBounds.Width * 4, PixelFormat.Format32bppPArgb, bits);
        }

        void Release()
        {
            if (canvas != null) { canvas.Dispose(); canvas = null; }
            if (dc != IntPtr.Zero) { if (oldBitmap != IntPtr.Zero) SelectObject(dc, oldBitmap); DeleteDC(dc); dc = IntPtr.Zero; }
            if (dib != IntPtr.Zero) { DeleteObject(dib); dib = IntPtr.Zero; }
        }

        public void Post(Action action)
        {
            try { if (IsHandleCreated && !IsDisposed) BeginInvoke(action); }
            catch (InvalidOperationException) { } // closing
        }

        public void Apply(List<Cmd> cmds, bool replace)
        {
            scene.Apply(cmds, replace, Now);
            Frame();
            if (scene.Items.Count > 0 && !timer.Enabled) timer.Start();
        }

        void Frame()
        {
            double now = Now;
            scene.Expire(now);
            if (scene.Items.Count == 0)
            {
                timer.Stop();
                if (shown) { Hide(); shown = false; }
                return;
            }
            if (SystemInformation.VirtualScreen != screenBounds || canvas == null) MakeCanvas();
            using (Graphics g = Graphics.FromImage(canvas))
            {
                g.Clear(Color.Transparent);
                g.TranslateTransform(-screenBounds.X, -screenBounds.Y); // commands use virtual-desktop pixels
                Painter.Render(g, scene.Items, now);
            }
            if (!shown)
            {
                Bounds = screenBounds;
                Show();
                shown = true;
            }
            var to = new PointI(); to.X = screenBounds.X; to.Y = screenBounds.Y;
            var size = new PointI(); size.X = screenBounds.Width; size.Y = screenBounds.Height;
            var from = new PointI();
            var blend = new BlendFunction(); blend.Op = 0; blend.Flags = 0; blend.Alpha = 255; blend.Format = 1; // source over, per-pixel alpha
            UpdateLayeredWindow(Handle, IntPtr.Zero, ref to, ref size, dc, ref from, 0, ref blend, 2);
            SetWindowPos(Handle, new IntPtr(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10); // stay on top, don't activate
            if (!scene.Animating(now)) timer.Stop(); // nothing moves: use no CPU until the next command
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing) { timer.Stop(); Release(); }
            base.Dispose(disposing);
        }
    }

    // ---------- The link to Kairo ----------
    public sealed class KairoLink
    {
        readonly Action<List<Cmd>, bool> onDraw;
        volatile bool stop;

        public KairoLink(Action<List<Cmd>, bool> onDraw) { this.onDraw = onDraw; }

        public void Stop() { stop = true; }

        static string BaseUrl()
        {
            string env = Environment.GetEnvironmentVariable("KAIRO_URL");
            return (string.IsNullOrEmpty(env) ? "http://127.0.0.1:47821" : env).TrimEnd('/');
        }

        static string Token()
        {
            string env = Environment.GetEnvironmentVariable("KAIRO_UI_TOKEN");
            if (!string.IsNullOrEmpty(env)) return env.Trim();
            string home = Environment.GetEnvironmentVariable("KAIRO_HOME");
            if (string.IsNullOrEmpty(home)) home = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".kairo");
            string path = Path.Combine(home, "ui_token");
            return File.Exists(path) ? File.ReadAllText(path).Trim() : "";
        }

        public void Run()
        {
            int delay = 500;
            while (!stop)
            {
                try
                {
                    var uri = new Uri(BaseUrl());
                    if (uri.Host != "127.0.0.1" && uri.Host != "localhost") throw new InvalidOperationException("Kairo must be on this PC.");
                    Session(new Uri("ws://" + uri.Host + ":" + uri.Port + "/ws"), Token());
                    delay = 500;
                }
                catch (Exception) { }
                for (int waited = 0; waited < delay && !stop; waited += 100) Thread.Sleep(100);
                delay = Math.Min(delay * 2, 8000);
            }
        }

        void Session(Uri uri, string token)
        {
            using (var ws = new ClientWebSocket())
            {
                ws.ConnectAsync(uri, CancellationToken.None).Wait();
                Send(ws, "{\"type\":\"hello\",\"token\":\"" + token.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\",\"client\":\"overlay\",\"version\":1}");
                var serializer = new JavaScriptSerializer { MaxJsonLength = 4 * 1024 * 1024 };
                var buffer = new byte[65536];
                var message = new MemoryStream();
                while (!stop && ws.State == WebSocketState.Open)
                {
                    WebSocketReceiveResult r = ws.ReceiveAsync(new ArraySegment<byte>(buffer), CancellationToken.None).Result;
                    if (r.MessageType == WebSocketMessageType.Close) break;
                    message.Write(buffer, 0, r.Count);
                    if (message.Length > 2 * 1024 * 1024) { message.SetLength(0); continue; } // oversize: drop it
                    if (!r.EndOfMessage) continue;
                    string text = Encoding.UTF8.GetString(message.ToArray());
                    message.SetLength(0);
                    try { Handle(serializer.DeserializeObject(text) as Dictionary<string, object>); }
                    catch (Exception) { } // a malformed message never ends the session
                }
            }
        }

        static void Send(ClientWebSocket ws, string json)
        {
            ws.SendAsync(new ArraySegment<byte>(Encoding.UTF8.GetBytes(json)), WebSocketMessageType.Text, true, CancellationToken.None).Wait();
        }

        void Handle(Dictionary<string, object> m)
        {
            if (m == null || Cmd.Str(m.ContainsKey("type") ? m["type"] : "") != "event") return;
            string topic = Cmd.Str(m.ContainsKey("topic") ? m["topic"] : "");
            Dictionary<string, object> payload = Cmd.Dict(m.ContainsKey("payload") ? m["payload"] : null);
            if (topic == "guardian.panic")
            {
                var clear = new Cmd(); clear.Kind = "clear";
                onDraw(new List<Cmd> { clear }, true);
                return;
            }
            if (topic != "ui.draw") return;
            var cmds = new List<Cmd>();
            foreach (object o in Cmd.List(payload.ContainsKey("commands") ? payload["commands"] : null))
            {
                Dictionary<string, object> d = o as Dictionary<string, object>;
                if (d != null) cmds.Add(Cmd.FromJson(d));
            }
            bool replace = payload.ContainsKey("replace") && payload["replace"] is bool && (bool)payload["replace"];
            onDraw(cmds, replace);
        }
    }

    // ---------- Self-test: renders every drawing type and checks the pixels ----------
    static class SelfTest
    {
        static int failures;
        static readonly StringBuilder log = new StringBuilder();

        static void Check(string name, bool ok)
        {
            log.AppendLine((ok ? "PASS " : "FAIL ") + name);
            if (!ok) failures++;
        }

        static Cmd Make(string kind, double[] pts, string label, string json)
        {
            var c = new Cmd();
            c.Id = kind + "_" + pts[0] + "_" + pts[1];
            c.Kind = kind; c.Pts = pts; c.Label = label; c.Width = kind == "highlight" ? 2 : 4;
            if (json != null)
                c.Data = new JavaScriptSerializer().DeserializeObject(json) as Dictionary<string, object>;
            return c;
        }

        static int Alpha(Bitmap b, int x, int y) { return b.GetPixel(x, y).A; }

        static int Painted(Bitmap b, Rectangle r)
        {
            int n = 0;
            for (int y = r.Top; y < r.Bottom; y++)
                for (int x = r.Left; x < r.Right; x++)
                    if (b.GetPixel(x, y).A > 0) n++;
            return n;
        }

        public static int Run(string outPath)
        {
            var cmds = new List<Cmd>
            {
                Make("arrow", new double[] { 100, 100, 300, 100 }, "Click here", null),
                Make("circle", new double[] { 400, 50, 500, 150 }, "", null),
                Make("box", new double[] { 600, 50, 700, 150 }, "", null),
                Make("highlight", new double[] { 100, 200, 300, 260 }, "", null),
                Make("text", new double[] { 400, 200, 600, 240 }, "Hello Kairo", null),
                Make("step", new double[] { 100, 300, 420, 400 }, "", "{\"index\":1,\"total\":3,\"text\":\"Open Settings, then click Personalization\"}"),
                Make("path", new double[] { 650, 200, 700, 260, 760, 210, 820, 280 }, "", null),
                Make("chart", new double[] { 500, 300, 900, 600 }, "", "{\"type\":\"bar\",\"title\":\"Sales\",\"labels\":[\"Q1\",\"Q2\",\"Q3\"],\"series\":[{\"name\":\"2026\",\"values\":[3,5,8]}]}"),
                Make("diagram", new double[] { 100, 450, 480, 700 }, "", "{\"nodes\":[{\"id\":\"a\",\"label\":\"Mic\",\"x\":180,\"y\":580},{\"id\":\"b\",\"label\":\"Brain\",\"x\":400,\"y\":580}],\"edges\":[{\"from\":\"a\",\"to\":\"b\",\"label\":\"audio\"}]}"),
                Make("chart", new double[] { 950, 300, 1300, 600 }, "", "{\"type\":\"pie\",\"title\":\"Share\",\"labels\":[\"A\",\"B\"],\"series\":[{\"name\":\"x\",\"values\":[60,40]}]}"),
                Make("chart", new double[] { 950, 50, 1300, 250 }, "", "{\"type\":\"line\",\"title\":\"Trend\",\"labels\":[\"a\",\"b\",\"c\"],\"series\":[{\"name\":\"s\",\"values\":[1,3,2]}]}")
            };

            var scene = new Scene();
            scene.Apply(cmds, false, 0);
            using (var bmp = new Bitmap(1400, 800, PixelFormat.Format32bppPArgb))
            {
                using (Graphics g = Graphics.FromImage(bmp))
                {
                    g.Clear(Color.Transparent);
                    Painter.Render(g, scene.Items, 5.0); // animations are finished by then
                }
                Check("arrow shaft is drawn", Alpha(bmp, 200, 100) > 200);
                Check("arrow leaves the rest empty", Alpha(bmp, 200, 170) == 0);
                Check("circle outline is drawn", Alpha(bmp, 499, 100) > 100 || Alpha(bmp, 500, 100) > 100 || Alpha(bmp, 498, 100) > 100);
                Check("circle centre stays empty", Alpha(bmp, 450, 100) == 0);
                Check("box edge is drawn", Painted(bmp, new Rectangle(598, 90, 6, 20)) > 20);
                Check("box inside stays empty", Alpha(bmp, 650, 100) == 0);
                Check("highlight fills with see-through colour", Alpha(bmp, 200, 230) > 0 && Alpha(bmp, 200, 230) < 255);
                Check("text chip is drawn", Alpha(bmp, 410, 220) > 200);
                Check("step card is drawn", Alpha(bmp, 110, 310) > 200);
                Check("path is drawn", Painted(bmp, new Rectangle(640, 190, 200, 100)) > 150);
                Check("bar chart panel and bars are drawn", Painted(bmp, new Rectangle(500, 300, 400, 300)) > 60000);
                Check("diagram nodes are drawn", Painted(bmp, new Rectangle(130, 560, 100, 40)) > 800 && Painted(bmp, new Rectangle(350, 560, 100, 40)) > 800);
                Check("pie chart is drawn", Painted(bmp, new Rectangle(950, 300, 350, 300)) > 40000);
                Check("line chart is drawn", Painted(bmp, new Rectangle(950, 50, 350, 200)) > 30000);
                Check("untouched area is transparent", Painted(bmp, new Rectangle(1320, 650, 60, 100)) == 0);
                if (!string.IsNullOrEmpty(outPath)) bmp.Save(outPath, ImageFormat.Png);
            }

            // Scene rules
            var s2 = new Scene();
            s2.Apply(cmds, false, 0);
            Check("scene keeps all commands", s2.Items.Count == cmds.Count);
            var clear = new Cmd(); clear.Kind = "clear";
            s2.Apply(new List<Cmd> { clear }, false, 1);
            Check("clear removes everything", s2.Items.Count == 0);
            var one = new Cmd(); one.Id = "x"; one.Kind = "box"; one.Pts = new double[] { 0, 0, 10, 10 }; one.TtlMs = 500;
            s2.Apply(new List<Cmd> { one }, false, 10);
            Check("ttl: still there before it runs out", !s2.Expire(10.3) && s2.Items.Count == 1);
            Check("ttl: gone after it runs out", s2.Expire(10.6) && s2.Items.Count == 0);
            var many = new List<Cmd>();
            for (int i = 0; i < 400; i++) { var m = new Cmd(); m.Id = "m" + i; m.Kind = "box"; m.Pts = new double[] { 0, 0, 5, 5 }; many.Add(m); }
            s2.Apply(many, true, 0);
            Check("scene is capped", s2.Items.Count == Scene.MaxCommands);
            var bad = Cmd.FromJson(new Dictionary<string, object> { { "kind", "arrow" }, { "points", new object[] { 1, "x", double.NaN, 4 } }, { "width", 9999 } });
            Check("bad numbers are dropped and clamped", bad.Pts.Length == 2 && bad.Width <= 24);

            log.AppendLine(failures == 0 ? "SELFTEST OK" : "SELFTEST FAILED: " + failures);
            // A Windows GUI program has no console: the results go to <out>.txt (and the console if redirected).
            try { if (!string.IsNullOrEmpty(outPath)) File.WriteAllText(outPath + ".txt", log.ToString()); } catch (Exception) { }
            try { Console.Write(log.ToString()); } catch (Exception) { }
            return failures == 0 ? 0 : 1;
        }
    }

    static class Program
    {
        [STAThread]
        static int Main(string[] args)
        {
            if (args.Length > 0 && args[0] == "--selftest")
                return SelfTest.Run(args.Length > 1 ? args[1] : null);
            bool first;
            using (var single = new Mutex(true, @"Local\KairoOverlay-running", out first))
            using (var quit = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\KairoOverlay--exit"))
            {
                if (!first)
                {
                    if (args.Length > 0 && args[0] == "--exit") quit.Set();
                    return 0;
                }
                if (args.Length > 0 && args[0] == "--exit") return 0;
                Application.EnableVisualStyles();
                var window = new OverlayWindow();
                var link = new KairoLink(delegate(List<Cmd> cmds, bool replace) { window.Post(delegate { window.Apply(cmds, replace); }); });
                var worker = new Thread(link.Run);
                worker.IsBackground = true;
                worker.Start();
                var watcher = new Thread(delegate() { quit.WaitOne(); link.Stop(); window.Post(Application.Exit); });
                watcher.IsBackground = true;
                watcher.Start();
                window.CreateControl();
                var handle = window.Handle; // creates the window (hidden) so Post works
                GC.KeepAlive(handle);
                try { Application.Run(); }
                finally { link.Stop(); window.Dispose(); GC.KeepAlive(single); }
            }
            return 0;
        }
    }
}
