"""
Reporting utilities: build a multi-panel usage report image (and individual panels)
from Booking/Room data in the database.

The main entry point is `build_usage_report(start_dt, end_dt, bucket, fmt)`.
It queries all bookings overlapping the time window, computes several summaries,
renders a composite figure (6 panels) plus per-panel images, saves them under
`/static/reports`, and returns:

    - main_fp : absolute path of the composite image (on disk)
    - per_urls: dict mapping panel keys -> cache-busted /static/ URLs
                keys: "composite", "br", "heat", "trend", "hod", "pie", "dur",
                      plus metadata keys: "root", "fmt", "saved_at"
    - saved_at: UTC datetime when the figures were saved

Panels:
  1) Bookings by Room (bar)
  2) Occupancy Heatmap (weekday x hour)
  3) Bookings Trend (per day/week/month)
  4) Starts by Hour of Day (bar)
  5) Status Mix (pie) over *all* statuses in the time window
  6) Avg Booking Duration by Room (bar, BOOKED+USED)
"""

from collections import defaultdict
from datetime import datetime, timedelta
import os
import math

import numpy as np
from matplotlib import pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from sqlalchemy import and_, func  # kept for potential future filters
from flask import current_app, url_for, make_response, render_template, redirect, request  # noqa: F401 (imported for potential route usage)

from .extensions import db
from app.models import Booking, Room, BookingStatus





def _bucket_key(dt: datetime, bucket: str) -> str:
    """
    Format a datetime into a "bucket key" string depending on granularity.

    Args:
        dt: datetime to bucket
        bucket: "day" | "week" | "month"

    Returns:
        str like "YYYY-MM-DD", "YYYY-W##", or "YYYY-MM".
    """
    if bucket == "month":
        return dt.strftime("%Y-%m")
    if bucket == "week":
        iso = dt.isocalendar()
        return f"{iso[0]}-W{iso[1]:02d}"
    # default to day
    return dt.strftime("%Y-%m-%d")





def _dur_hours(b: Booking) -> float:
    """Compute a booking's duration in hours (never negative)."""
    return max(0.0, (b.end_ts - b.start_ts).total_seconds() / 3600.0)





def _int_ticks(ax):
    """
    Force integer ticks on the Y axis for count charts
    (keeps labels neat when values are small).
    """
    vals = ax.get_ylim()
    hi = max(1, math.ceil(vals[1]))
    ax.set_yticks(range(0, hi + 1, max(1, hi // 6)))



# [ENHANCEMENT: Prediction Dashboard] Multi panel PNG builder for admin exports (usage + health).
# [PATTERN: BUILDER] Assemble a multi panel report step by step (aggregate -> draw -> save -> return URLs).
def build_usage_report(
    start_dt: datetime,
    end_dt: datetime,
    bucket: str = "day",
    fmt: str = "png",
) -> tuple[str, dict, datetime]:
    """
    Build a multi-panel usage report figure plus per-panel images.

    Data:
      - We consider bookings overlapping [start_dt, end_dt).
      - For most panels we only count BOOKED and USED bookings (i.e., active/real usage).
      - Status pie includes all statuses found within overlapping bookings.

    Args:
        start_dt: inclusive start of reporting window (UTC recommended)
        end_dt:   exclusive end of reporting window
        bucket:   aggregation granularity for trend panel: "day" | "week" | "month"
        fmt:      image format "png" | "jpg" | "jpeg" (jpeg normalized to "jpg")

    Returns:
        (main_abs_path, per_urls_dict, saved_at_utc)
    """
    #Normalize and validate 'fmt'
    fmt = (fmt or "png").lower()
    if fmt not in {"png", "jpg", "jpeg"}:
        fmt = "png"
    if fmt == "jpeg":
        fmt = "jpg"

    #Query all bookings that overlap the window
    rows = (
        db.session.query(Booking, Room)
        .join(Room, Booking.room_id == Room.id)
        .filter(Booking.start_ts < end_dt, Booking.end_ts > start_dt)
        .all()
    )

    # Active bookings used for most panels (BOOKED + USED only)
    act_rows = [(b, r) for (b, r) in rows if b.status in (BookingStatus.BOOKED, BookingStatus.USED, BookingStatus.COMPLETED)]



    # ---- 1) Bookings by Room -------------------------------------------------
    per_room = defaultdict(int)
    for b, r in act_rows:
        per_room[r.code] += 1
    # Sort by count desc, then code asc for stable labeling
    room_codes = sorted(per_room.keys(), key=lambda c: (-per_room[c], c))
    room_counts = [per_room[k] for k in room_codes]



    # ---- 2) Occupancy heatmap (weekday x hour) -------------------------------
    # Grid is 7 x 24, count of occupied hours in the window
    heat = np.zeros((7, 24), dtype=int)
    for b, _r in act_rows:
        # Clip booking interval to reporting window
        s = max(b.start_ts, start_dt)
        e = min(b.end_ts, end_dt)
        cur = s.replace(minute=0, second=0, microsecond=0)
        while cur < e:
            heat[cur.weekday(), cur.hour] += 1
            cur += timedelta(hours=1)



    # ---- 3) Trend line (per bucket) -----------------------------------------
    trend = defaultdict(int)
    for b, _r in act_rows:
        st = max(b.start_ts, start_dt)  # when counting, consider the bucket of the start
        if st <= end_dt:
            trend[_bucket_key(st, bucket)] += 1
    trend_keys = sorted(trend.keys())
    trend_vals = [trend[k] for k in trend_keys]



    # ---- 4) Starts by hour of day -------------------------------------------
    hod_counts = [0] * 24
    for b, _r in act_rows:
        hod_counts[b.start_ts.hour] += 1



    # ---- 5) Status pie (over all rows, not just active) ---------------------
    status_counts = defaultdict(int)
    for b, _r in rows:
        status_counts[b.status.value] += 1
    status_labels = list(status_counts.keys())
    status_vals = [status_counts[k] for k in status_labels]



    # ---- 6) Avg duration by room (BOOKED+USED) ------------------------------
    dur_sum, dur_n = defaultdict(float), defaultdict(int)
    for b, r in act_rows:
        dur_sum[r.code] += _dur_hours(b)
        dur_n[r.code] += 1
    dur_codes = sorted(dur_sum.keys())
    dur_avgs = [(dur_sum[c] / dur_n[c]) if dur_n[c] else 0.0 for c in dur_codes]

    # ---- Style constants -----------------------------------------------------
    FG = "#e8eef6"         # Foreground text color for dark theme
    GRID = "#253043"       # Gridline color
    BORDER = "#263041"     # Pie wedge border
    # Heatmap colormap: dark-to-bright red gradient
    reds = LinearSegmentedColormap.from_list(
        "UiReds", ["#1a0e10", "#7b0f17", "#b1131f", "#e11d2e", "#ff5a6a"], N=256
    )



    def fig_ax(w=7.6, h=5.2):
        """
        Helper to create a dark-themed matplotlib figure and a single axis.
        """
        f = plt.figure(figsize=(w, h), dpi=140)
        f.patch.set_facecolor("#0b0f17")
        a = f.add_subplot(111, facecolor="#0b0f17")
        return f, a

    # ---- Output filenames/dirs ----------------------------------------------
    saved_at = datetime.utcnow()
    fname_root = f"usage_{start_dt:%Y%m%d}_{end_dt:%Y%m%d}_{bucket}_{saved_at:%H%M%S}"
    out_dir = os.path.join(current_app.root_path, "static", "reports")
    os.makedirs(out_dir, exist_ok=True)




    def save_fig(f, suffix):
        """
        Save the figure with suffix, close it, and return a cache-busted /static URL.
        """
        fp = os.path.join(out_dir, f"{fname_root}{suffix}.{fmt}")
        f.savefig(fp, facecolor=f.get_facecolor(), bbox_inches="tight", dpi=140)
        plt.close(f)
        mt = int(os.path.getmtime(fp))  # cache-bust by mtime
        return url_for("static", filename=f"reports/{os.path.basename(fp)}") + f"?v={mt}"

    # ==========================================================================
    # Composite figure (3x2 grid)
    # ==========================================================================
    fig = plt.figure(figsize=(16, 10.5), dpi=140)
    fig.patch.set_facecolor("#0b0f17")
    gs = fig.add_gridspec(3, 2, height_ratios=[1.05, 1.1, 1.0], wspace=0.3, hspace=0.45)



    # ---- Panel 1: Bookings by Room ------------------------------------------
    ax1 = fig.add_subplot(gs[0, 0], facecolor="#0b0f17")
    if room_codes:
        b1 = ax1.bar(room_codes, room_counts, color="#b1131f", edgecolor="#2a0a0d", linewidth=0.8)
        ax1.set_title("Bookings by Room (BOOKED+USED)", color=FG, fontsize=12)
        ax1.set_ylabel("Bookings", color=FG)
        ax1.tick_params(axis="x", rotation=45, colors=FG)
        ax1.tick_params(axis="y", colors=FG)
        _int_ticks(ax1)
        ax1.grid(axis="y", alpha=0.18, linestyle="--", color=GRID)
        ax1.bar_label(b1, labels=[str(v) for v in room_counts], padding=3, color=FG, fontsize=9)
        ax1.margins(x=0.02)
    else:
        # Graceful "no data" panel
        ax1.text(0.5, 0.5, "No data", ha="center", va="center", color=FG)
        ax1.set_axis_off()



    # ---- Panel 2: Occupancy Heatmap -----------------------------------------
    ax2 = fig.add_subplot(gs[0, 1], facecolor="#0b0f17")
    if heat.sum() > 0:
        im = ax2.imshow(heat, aspect="auto", cmap=reds)
        ax2.set_title("Occupancy Heatmap (weekday × hour)", color=FG, fontsize=12)
        ax2.set_xlabel("Hour", color=FG)
        ax2.set_ylabel("Weekday", color=FG)
        ax2.set_xticks(range(0, 24, 2))
        ax2.set_yticks(range(7))
        ax2.set_yticklabels(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], color=FG)
        ax2.tick_params(axis="x", colors=FG)
        cbar = fig.colorbar(im, ax=ax2, fraction=0.046, pad=0.04)
        cbar.ax.set_ylabel("Occupied hours", rotation=270, labelpad=14, color=FG)
        for t in cbar.ax.get_yticklabels():
            t.set_color(FG)
    else:
        ax2.text(0.5, 0.5, "No data", ha="center", va="center", color=FG)
        ax2.set_axis_off()



    # ---- Panel 3: Trend (per bucket) ----------------------------------------
    ax3 = fig.add_subplot(gs[1, 0], facecolor="#0b0f17")
    if trend_keys:
        ax3.plot(trend_keys, trend_vals, linewidth=2.0, marker="o", color="#e11d2e")
        # Annotate each point with its value
        for x, y in zip(trend_keys, trend_vals):
            ax3.annotate(str(y), (x, y), textcoords="offset points", xytext=(0, 6), ha="center", color=FG, fontsize=9)
        ax3.set_title(f"Bookings Trend (per {bucket})", color=FG, fontsize=12)
        ax3.set_xlabel(bucket.capitalize(), color=FG)
        ax3.set_ylabel("Bookings", color=FG)
        ax3.tick_params(axis="x", rotation=45, colors=FG)
        ax3.tick_params(axis="y", colors=FG)
        _int_ticks(ax3)
        ax3.grid(alpha=0.18, linestyle="--", color=GRID)
    else:
        ax3.text(0.5, 0.5, "No data", ha="center", va="center", color=FG)
        ax3.set_axis_off()



    # ---- Panel 4: Hour-of-day starts ----------------------------------------
    ax4 = fig.add_subplot(gs[1, 1], facecolor="#0b0f17")
    if sum(hod_counts) > 0:
        b4 = ax4.bar(range(24), hod_counts, color="#b1131f", edgecolor="#2a0a0d", linewidth=0.8)
        ax4.set_title("Starts by Hour of Day (BOOKED+USED)", color=FG, fontsize=12)
        ax4.set_xlabel("Hour", color=FG)
        ax4.set_ylabel("Starts", color=FG)
        ax4.set_xticks(range(0, 24, 2))
        ax4.tick_params(axis="x", colors=FG)
        ax4.tick_params(axis="y", colors=FG)
        _int_ticks(ax4)
        ax4.grid(axis="y", alpha=0.18, linestyle="--", color=GRID)
        ax4.bar_label(b4, labels=[str(v) for v in hod_counts], padding=3, color=FG, fontsize=9)
    else:
        ax4.text(0.5, 0.5, "No data", ha="center", va="center", color=FG)
        ax4.set_axis_off()



    # ---- Panel 5: Status Mix (pie) ------------------------------------------
    ax5 = fig.add_subplot(gs[2, 0], facecolor="#0b0f17")
    if status_vals:
        total = sum(status_vals)
        labels = [f"{lbl} ({val}, {val/total:.0%})" for lbl, val in zip(status_labels, status_vals)]
        ax5.pie(
            status_vals,
            labels=status_labels,           # labels outside wedges
            autopct="%d",                   # draw absolute counts inside wedges
            startangle=90,
            wedgeprops=dict(edgecolor=BORDER),
            textprops=dict(color=FG, fontsize=11),
            labeldistance=1.08,
        )
        ax5.set_title("Status Mix (All statuses)", color=FG, fontsize=12)
    else:
        ax5.text(0.5, 0.5, "No data", ha="center", va="center", color=FG)
        ax5.set_axis_off()



    # ---- Panel 6: Avg duration by room --------------------------------------
    ax6 = fig.add_subplot(gs[2, 1], facecolor="#0b0f17")
    if dur_codes:
        b6 = ax6.bar(dur_codes, dur_avgs, color="#7b0f17", edgecolor="#2a0a0d", linewidth=0.8)
        ax6.set_title("Avg Booking Duration by Room (hours, BOOKED+USED)", color=FG, fontsize=12)
        ax6.set_ylabel("Hours", color=FG)
        ax6.tick_params(axis="x", rotation=45, colors=FG)
        ax6.tick_params(axis="y", colors=FG)
        ax6.grid(axis="y", alpha=0.18, linestyle="--", color=GRID)
        ax6.bar_label(b6, labels=[f"{v:.1f}" for v in dur_avgs], padding=3, color=FG, fontsize=9)
        ax6.margins(x=0.02)
    else:
        ax6.text(0.5, 0.5, "No data", ha="center", va="center", color=FG)
        ax6.set_axis_off()



    # ---- Title and save composite -------------------------------------------
    fig.suptitle(
        f"Usage Report • {start_dt:%Y-%m-%d %H:%M} → {end_dt:%Y-%m-%d %H:%M} (UTC)",
        fontsize=14, fontweight="bold", y=0.995, color=FG
    )
    composite_url = save_fig(fig, "")




    # ==========================================================================
    # Individual panels: save each to its own file for flexible embedding
    # ==========================================================================
    per_urls = {}

    # Bookings by Room
    f, a = fig_ax()
    if room_codes:
        b = a.bar(room_codes, room_counts, color="#b1131f", edgecolor="#2a0a0d", linewidth=0.8)
        a.set_title("Bookings by Room (BOOKED+USED)", color=FG)
        a.set_ylabel("Bookings", color=FG)
        a.tick_params(axis="x", rotation=45, colors=FG)
        a.tick_params(axis="y", colors=FG)
        _int_ticks(a)
        a.grid(axis="y", alpha=0.18, linestyle="--", color=GRID)
        a.bar_label(b, [str(v) for v in room_counts], padding=3, color=FG, fontsize=9)
    else:
        a.text(0.5, 0.5, "No data", ha="center", va="center", color=FG)
        a.set_axis_off()
    per_urls["br"] = save_fig(f, "_br")



    # Heatmap
    f, a = fig_ax()
    if heat.sum() > 0:
        im = a.imshow(heat, aspect="auto", cmap=reds)
        a.set_title("Occupancy Heatmap (weekday × hour)", color=FG)
        a.set_xlabel("Hour", color=FG)
        a.set_ylabel("Weekday", color=FG)
        a.set_xticks(range(0, 24, 2))
        a.set_yticks(range(7))
        a.set_yticklabels(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], color=FG)
        a.tick_params(axis="x", colors=FG)
        cbar = f.colorbar(im, ax=a, fraction=0.046, pad=0.04)
        cbar.ax.set_ylabel("Occupied hours", rotation=270, labelpad=14, color=FG)
        for t in cbar.ax.get_yticklabels():
            t.set_color(FG)
    else:
        a.text(0.5, 0.5, "No data", ha="center", va="center", color=FG)
        a.set_axis_off()
    per_urls["heat"] = save_fig(f, "_heat")



    # Trend
    f, a = fig_ax()
    if trend_keys:
        a.plot(trend_keys, trend_vals, linewidth=2.0, marker="o", color="#e11d2e")
        for x, y in zip(trend_keys, trend_vals):
            a.annotate(str(y), (x, y), textcoords="offset points", xytext=(0, 6), ha="center", color=FG, fontsize=9)
        a.set_title(f"Bookings Trend (per {bucket})", color=FG)
        a.set_xlabel(bucket.capitalize(), color=FG)
        a.set_ylabel("Bookings", color=FG)
        a.tick_params(axis="x", rotation=45, colors=FG)
        a.tick_params(axis="y", colors=FG)
        _int_ticks(a)
        a.grid(alpha=0.18, linestyle="--", color=GRID)
    else:
        a.text(0.5, 0.5, "No data", ha="center", va="center", color=FG)
        a.set_axis_off()
    per_urls["trend"] = save_fig(f, "_trend")



    # Hour-of-day starts
    f, a = fig_ax()
    if sum(hod_counts) > 0:
        b = a.bar(range(24), hod_counts, color="#b1131f", edgecolor="#2a0a0d", linewidth=0.8)
        a.set_title("Starts by Hour of Day (BOOKED+USED)", color=FG)
        a.set_xlabel("Hour", color=FG)
        a.set_ylabel("Starts", color=FG)
        a.set_xticks(range(0, 24, 2))
        a.tick_params(axis="x", colors=FG)
        a.tick_params(axis="y", colors=FG)
        _int_ticks(a)
        a.grid(axis="y", alpha=0.18, linestyle="--", color=GRID)
        a.bar_label(b, labels=[str(v) for v in hod_counts], padding=3, color=FG, fontsize=9)
    else:
        a.text(0.5, 0.5, "No data", ha="center", va="center", color=FG)
        a.set_axis_off()
    per_urls["hod"] = save_fig(f, "_hod")



    # Status mix (pie)
    f, a = fig_ax()
    if status_vals:
        total = sum(status_vals)
        labels = [f"{lbl} ({val}, {val/total:.0%})" for lbl, val in zip(status_labels, status_vals)]
        a.pie(
            status_vals,
            labels=labels,              # include percentages in labels
            autopct=None,               # counts shown via labels; no autopct here
            startangle=90,
            wedgeprops=dict(edgecolor=BORDER),
            textprops=dict(color=FG, fontsize=12),
            labeldistance=1.08,
        )
        a.set_title("Status Mix (All statuses)", color=FG)
    else:
        a.text(0.5, 0.5, "No data", ha="center", va="center", color=FG)
        a.set_axis_off()
    per_urls["pie"] = save_fig(f, "_pie")



    # Avg duration by room
    f, a = fig_ax()
    if dur_codes:
        b = a.bar(dur_codes, dur_avgs, color="#7b0f17", edgecolor="#2a0a0d", linewidth=0.8)
        a.set_title("Avg Booking Duration by Room (hours, BOOKED+USED)", color=FG)
        a.set_ylabel("Hours", color=FG)
        a.tick_params(axis="x", rotation=45, colors=FG)
        a.tick_params(axis="y", colors=FG)
        a.grid(axis="y", alpha=0.18, linestyle="--", color=GRID)
        a.bar_label(b, labels=[f"{v:.1f}" for v in dur_avgs], padding=3, color=FG, fontsize=9)
        a.margins(x=0.02)
    else:
        a.text(0.5, 0.5, "No data", ha="center", va="center", color=FG)
        a.set_axis_off()
    per_urls["dur"] = save_fig(f, "_dur")



    # ---- Final outputs -------------------------------------------------------
    main_abs = os.path.join(out_dir, f"{fname_root}.{fmt}")
    per_urls["composite"] = composite_url
    per_urls["root"] = fname_root
    per_urls["fmt"] = fmt
    per_urls["saved_at"] = saved_at.strftime("%Y-%m-%d %H:%M UTC")

    return main_abs, per_urls, saved_at
