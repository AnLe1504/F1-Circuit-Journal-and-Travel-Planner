# ─────────────────────────────────────────────────────────────────────────────
# pages/2_Circuit_Explorer.py  —  Browse, filter, and explore circuits
#
# Three visual layers:
#   ① Filter bar  — search, country, year (from visits), sort, status tabs
#   ② Card grid   — 3-column, color-coded border, badges, gradient rating bar
#   ③ Detail panel — Wikipedia image + extract, metrics, full visit history,
#                    inline edit/delete, "Log a Visit" + "Add to Bucket List"
#
# Card border colors:
#   teal  (#14b8a6) — visited
#   blue  (#3b82f6) — on a planned trip (in My Trips, not yet attended)
#   amber (#f59e0b) — custom circuit (user-added)
#   red   (#ef4444) — bucket list only (not visited, not on a trip)
#   slate (#cbd5e1) — unvisited API circuit
#
# Default sort: upcoming race date first, then past races, then off-calendar.
# ─────────────────────────────────────────────────────────────────────────────

import streamlit as st
from collections import Counter
from datetime import date

from db    import get_connection
from utils import (
    rating_bar_html,
    sort_circuits_by_race_date,
    get_race_info_for_city,
    fetch_wikipedia_summary,
    LAP_LENGTHS,
)
import urllib.parse


st.set_page_config(page_title="Circuit Explorer", page_icon="🗺️", layout="wide")
st.title("🗺️ Circuit Explorer")
st.caption("Browse every circuit, check your history, and jump straight into logging.")
st.divider()


# ── Global CSS: uniform card height + hover-expanding color strip ─────────────
st.markdown(
    """
    <style>
    /* Uniform card min-height so all cards in a row align at the bottom */
    div[data-testid="stVerticalBlock"] > div[data-testid="stVerticalBlockBorderWrapper"] {
        min-height: 340px;
    }

    /* Hover-expanding colored status strip at card top */
    .status-strip {
        height: 4px;
        border-radius: 3px;
        margin-bottom: 8px;
        overflow: hidden;
        transition: height 0.2s ease;
        display: flex;
        align-items: center;
        justify-content: center;
        cursor: default;
    }
    .status-strip span {
        color: white;
        font-size: 0;
        font-weight: 600;
        white-space: nowrap;
        transition: font-size 0.15s ease;
    }
    .status-strip:hover {
        height: 24px;
    }
    .status-strip:hover span {
        font-size: 0.72em;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


# ─────────────────────────────────────────────────────────────────────────────
# SESSION STATE
# ─────────────────────────────────────────────────────────────────────────────
if "selected_circuit_id"   not in st.session_state:
    st.session_state.selected_circuit_id   = None
if "editing_visit_id_exp"  not in st.session_state:
    st.session_state.editing_visit_id_exp  = None
if "deleting_visit_id_exp" not in st.session_state:
    st.session_state.deleting_visit_id_exp = None
if "show_add_bl_form"      not in st.session_state:
    st.session_state.show_add_bl_form      = False


# ─────────────────────────────────────────────────────────────────────────────
# CARD COLOR  — priority: visited > planned trip > custom > bucket list > default
# ─────────────────────────────────────────────────────────────────────────────
def card_color(visit_count: int, source: str, on_bucket_list: int, trip_planned: int) -> tuple[str, str]:
    """Returns (hex_color, status_label)."""
    if visit_count > 0:
        return "#14b8a6", "Visited"
    if trip_planned:
        return "#3b82f6", "Planned Trip"
    if source == "custom":
        return "#f59e0b", "Custom"
    if on_bucket_list:
        return "#ef4444", "Bucket List"
    return "#64748b", "Not Visited"


# ─────────────────────────────────────────────────────────────────────────────
# EXPLORE BUTTONS helper (Google search URLs — no API key)
# ─────────────────────────────────────────────────────────────────────────────
def explore_buttons(city: str, country: str, month: str | None = None):
    if not city:
        return
    suffix = f" {month}" if month else ""
    tourist_url = f"https://www.google.com/search?q={urllib.parse.quote(f'{city} {country} tourist attractions{suffix}')}"
    hotel_url   = f"https://www.google.com/search?q={urllib.parse.quote(f'hotels in {city} {country}')}"
    c1, c2 = st.columns(2)
    c1.link_button(f"🗺️ Explore {city}{suffix}", tourist_url)
    c2.link_button(f"🏨 Hotels in {city}", hotel_url)


# ─────────────────────────────────────────────────────────────────────────────
# PRIORITY options for bucket list mini-form
# ─────────────────────────────────────────────────────────────────────────────
PRIORITY_OPTS = {
    "🏆 Dream":   "dream",
    "🎯 Likely":  "likely",
    "📅 Someday": "someday",
}


# ═══════════════════════════════════════════════════════════════════════════════
# SECTION 1 — FILTER BAR
# ═══════════════════════════════════════════════════════════════════════════════

conn = get_connection()
cur  = conn.cursor()

cur.execute("SELECT DISTINCT country FROM circuits ORDER BY country;")
country_list = ["All Countries"] + [r[0] for r in cur.fetchall()]

cur.execute("SELECT DISTINCT race_year FROM circuit_visits ORDER BY race_year DESC;")
year_list = ["All Years"] + [str(r[0]) for r in cur.fetchall()]

cur.close()
conn.close()

col_s, col_c, col_y, col_sort = st.columns([3, 2, 1.5, 2])
search_term      = col_s.text_input("🔍 Search", placeholder="Name or country…", label_visibility="collapsed")
selected_country = col_c.selectbox("Country", country_list, label_visibility="collapsed")
selected_year    = col_y.selectbox("Year", year_list, label_visibility="collapsed")

SORT_OPTIONS = {
    "Sort: Upcoming Race":  "upcoming",
    "Sort: Country":        "c.country, c.name",
    "Sort: Name":           "c.name",
    "Sort: Avg Rating":     "avg_rating DESC NULLS LAST",
    "Sort: Date Added":     "c.created_at DESC",
}
sort_selection = col_sort.selectbox("Sort", list(SORT_OPTIONS.keys()), label_visibility="collapsed")

STATUS_OPTS = ["All", "Visited", "Not Visited", "On Bucket List", "Planned Trip", "Custom"]
status_filter = st.radio("Status", STATUS_OPTS, horizontal=True, label_visibility="collapsed")

st.divider()


# ═══════════════════════════════════════════════════════════════════════════════
# SECTION 2 — QUERY
# ═══════════════════════════════════════════════════════════════════════════════

conditions = []
params     = []

if search_term.strip():
    conditions.append("(c.name ILIKE %s OR c.country ILIKE %s)")
    like = f"%{search_term.strip()}%"
    params += [like, like]

if selected_country != "All Countries":
    conditions.append("c.country = %s")
    params.append(selected_country)

if selected_year != "All Years":
    conditions.append("cv.race_year = %s")
    params.append(int(selected_year))

where_clause = ("WHERE " + " AND ".join(conditions)) if conditions else ""

sql_order = SORT_OPTIONS.get(sort_selection, "c.name")
if sql_order == "upcoming":
    sql_order = "c.name"

main_sql = f"""
    SELECT
        c.id,
        c.name,
        c.country,
        c.city,
        c.lap_length_km,
        c.first_gp_year,
        c.source,
        COUNT(DISTINCT cv.id) FILTER (WHERE cv.attended = true)    AS visit_count,
        ROUND(AVG(cv.personal_rating), 1)                           AS avg_rating,
        MAX(CASE WHEN bl.circuit_id IS NOT NULL THEN 1 ELSE 0 END)  AS on_bucket_list,
        MAX(CASE WHEN t.status = 'planned'
                  AND cv.attended = false THEN 1 ELSE 0 END)         AS trip_planned
    FROM circuits c
    LEFT JOIN circuit_visits cv ON cv.circuit_id = c.id
    LEFT JOIN trips          t  ON cv.trip_id    = t.id
    LEFT JOIN bucket_list    bl ON bl.circuit_id = c.id
    {where_clause}
    GROUP BY c.id
    ORDER BY {sql_order};
"""

conn = get_connection()
cur  = conn.cursor()
cur.execute(main_sql, tuple(params))
col_names = [d[0] for d in cur.description]
all_rows  = [dict(zip(col_names, row)) for row in cur.fetchall()]
cur.close()
conn.close()

if status_filter == "Visited":
    circuits = [r for r in all_rows if r["visit_count"] > 0]
elif status_filter == "Not Visited":
    circuits = [r for r in all_rows if r["visit_count"] == 0]
elif status_filter == "On Bucket List":
    circuits = [r for r in all_rows if r["on_bucket_list"]]
elif status_filter == "Planned Trip":
    circuits = [r for r in all_rows if r["trip_planned"]]
elif status_filter == "Custom":
    circuits = [r for r in all_rows if r["source"] == "custom"]
else:
    circuits = all_rows

if sort_selection == "Sort: Upcoming Race":
    circuits = sort_circuits_by_race_date(circuits)

st.markdown(f"**{len(circuits)} circuit{'s' if len(circuits) != 1 else ''} found**")

# Color key legend
st.markdown(
    '<div style="display:flex;gap:16px;flex-wrap:wrap;font-size:0.8em;margin-bottom:4px;">'
    '<span><span style="display:inline-block;width:12px;height:12px;background:#14b8a6;border-radius:2px;"></span> Visited</span>'
    '<span><span style="display:inline-block;width:12px;height:12px;background:#3b82f6;border-radius:2px;"></span> Planned Trip</span>'
    '<span><span style="display:inline-block;width:12px;height:12px;background:#f59e0b;border-radius:2px;"></span> Custom</span>'
    '<span><span style="display:inline-block;width:12px;height:12px;background:#ef4444;border-radius:2px;"></span> Bucket List</span>'
    '<span><span style="display:inline-block;width:12px;height:12px;background:#64748b;border-radius:2px;"></span> Not Visited</span>'
    '</div>',
    unsafe_allow_html=True,
)


# ═══════════════════════════════════════════════════════════════════════════════
# SECTION 3 — CIRCUIT CARD GRID
# ═══════════════════════════════════════════════════════════════════════════════

if not circuits:
    st.info("No circuits match your filters.")
else:
    today    = date.today()
    cur_year = today.year

    for i in range(0, len(circuits), 3):
        grid_cols = st.columns(3)

        for j, c in enumerate(circuits[i : i + 3]):
            with grid_cols[j]:
                color, status_label = card_color(
                    c["visit_count"], c["source"], c["on_bucket_list"], c["trip_planned"]
                )
                race_info = get_race_info_for_city(c.get("city") or "", cur_year)

                with st.container(border=True):
                    # Hover-expanding color strip — text hidden until hover
                    st.markdown(
                        f'<div class="status-strip" style="background:{color};">'
                        f'<span>{status_label}</span></div>',
                        unsafe_allow_html=True,
                    )

                    # Circuit name + location
                    city_str = f"{c['city']}, " if c["city"] else ""
                    st.markdown(f"**{c['name']}**")
                    st.caption(f"📍 {city_str}{c['country']}")

                    # Race date
                    if race_info and race_info.get("date"):
                        rd = race_info["date"]
                        if rd >= today:
                            days = (rd - today).days
                            day_label = f"{days}d away" if days > 0 else "**TODAY**"
                            st.caption(f"🏁 {rd.strftime('%b %d, %Y')} · {day_label}")
                        else:
                            st.caption(f"🏁 {rd.strftime('%b %d, %Y')} (past)")

                    # Visit count + gradient rating bar
                    stat1, stat2 = st.columns(2)
                    stat1.metric("Visits", c["visit_count"])
                    with stat2:
                        st.caption("Avg Rating")
                        st.markdown(
                            rating_bar_html(c["avg_rating"], width_px=70),
                            unsafe_allow_html=True,
                        )

                    # View Details toggle
                    is_sel    = st.session_state.selected_circuit_id == c["id"]
                    btn_label = "🔼 Close Details" if is_sel else "📋 View Details"
                    if st.button(btn_label, key=f"detail_btn_{c['id']}", use_container_width=True):
                        if is_sel:
                            st.session_state.selected_circuit_id   = None
                            st.session_state.editing_visit_id_exp  = None
                            st.session_state.deleting_visit_id_exp = None
                            st.session_state.show_add_bl_form      = False
                        else:
                            st.session_state.selected_circuit_id   = c["id"]
                            st.session_state.editing_visit_id_exp  = None
                            st.session_state.deleting_visit_id_exp = None
                            st.session_state.show_add_bl_form      = False
                        st.rerun()


# ═══════════════════════════════════════════════════════════════════════════════
# SECTION 4 — DETAIL PANEL
# ═══════════════════════════════════════════════════════════════════════════════

sel_id = st.session_state.selected_circuit_id

if sel_id is not None:
    st.divider()

    conn = get_connection()
    cur  = conn.cursor()
    cur.execute(
        "SELECT id, name, country, city, lap_length_km, first_gp_year, source FROM circuits WHERE id = %s;",
        (sel_id,)
    )
    cinfo = cur.fetchone()

    cur.execute(
        """
        SELECT cv.id AS visit_id, cv.race_year, t.trip_name, cv.ticket_type,
               cv.seating_section, cv.personal_rating, cv.personal_notes,
               cv.attended, cv.trip_id, cv.circuit_id
        FROM circuit_visits cv
        JOIN trips t ON t.id = cv.trip_id
        WHERE cv.circuit_id = %s
        ORDER BY cv.race_year DESC;
        """,
        (sel_id,)
    )
    vcols  = [d[0] for d in cur.description]
    visits = [dict(zip(vcols, r)) for r in cur.fetchall()]

    cur.execute("SELECT id FROM bucket_list WHERE circuit_id = %s;", (sel_id,))
    already_on_bl = cur.fetchone() is not None
    cur.close()
    conn.close()

    if not cinfo:
        st.warning("Circuit not found.")
        st.session_state.selected_circuit_id = None
    else:
        _, c_name, c_country, c_city, c_lap, c_first, c_source = cinfo

        # ── Race info (date, etc.) from schedule ───────────────────────────
        cur_yr    = date.today().year
        race_info = get_race_info_for_city(c_city or "", cur_yr)

        # ── Lap length: DB first, then LAP_LENGTHS hard-coded dict ─────────
        city_l      = (c_city or "").lower()
        display_lap = float(c_lap) if c_lap else LAP_LENGTHS.get(city_l)
        if not display_lap:
            for k, v in LAP_LENGTHS.items():
                if city_l in k or k in city_l:
                    display_lap = v
                    break

        # ── Wikipedia enrichment ────────────────────────────────────────────
        wiki = fetch_wikipedia_summary(c_name)

        # ── Panel header ────────────────────────────────────────────────────
        hdr_left, hdr_right = st.columns([3, 2])
        with hdr_left:
            st.subheader(f"📍 {c_name}")
            city_display = f"{c_city}, " if c_city else ""
            st.caption(f"{city_display}{c_country}")
            meta = []
            if display_lap:
                meta.append(f"Lap: {display_lap:.3f} km")
            if c_first:
                meta.append(f"First GP: {c_first}")
            if meta:
                st.caption("  ·  ".join(meta))
            if c_source == "custom":
                st.caption("✏️ Custom circuit")

        with hdr_right:
            act1, act2 = st.columns(2)
            if act1.button("📍 Log a Visit", key="detail_log_visit", use_container_width=True):
                st.session_state["prefill_circuit_id"] = sel_id
                st.switch_page("pages/3_Log_a_Visit.py")

            if already_on_bl:
                act2.button("⭐ On Bucket List", key="detail_add_bl",
                            disabled=True, use_container_width=True,
                            help="Already on your bucket list")
            else:
                if act2.button("⭐ Add to List", key="detail_add_bl", use_container_width=True):
                    st.session_state.show_add_bl_form = not st.session_state.show_add_bl_form

        # ── Wikipedia image + extract ───────────────────────────────────────
        if wiki.get("thumbnail_url") or wiki.get("extract"):
            wiki_left, wiki_right = st.columns([1, 2])
            if wiki.get("thumbnail_url"):
                try:
                    wiki_left.image(wiki["thumbnail_url"], caption=c_name, use_container_width=True)
                except Exception:
                    pass
            with wiki_right:
                if race_info and race_info.get("date"):
                    rd    = race_info["date"]
                    days  = (rd - date.today()).days
                    if days >= 0:
                        st.info(f"🏁 Next race: **{rd.strftime('%B %d, %Y')}** ({days} days away)")
                    else:
                        st.caption(f"🏁 Last held: {rd.strftime('%B %d, %Y')}")

                if wiki.get("extract"):
                    sentences = wiki["extract"].split(". ")
                    snippet = ". ".join(sentences[:3]) + ("." if len(sentences) > 3 else "")
                    st.markdown(snippet)

                if wiki.get("page_url"):
                    st.markdown(f"[📖 Wikipedia]({wiki['page_url']})")

                if c_city:
                    month = race_info["date"].strftime("%B") if race_info and race_info.get("date") else None
                    explore_buttons(c_city, c_country, month)
        else:
            # No Wikipedia data — still show race date + explore buttons
            if race_info and race_info.get("date"):
                rd   = race_info["date"]
                days = (rd - date.today()).days
                if days >= 0:
                    st.info(f"🏁 Next race: **{rd.strftime('%B %d, %Y')}** ({days} days away)")
                else:
                    st.caption(f"🏁 Last held: {rd.strftime('%B %d, %Y')}")
            if c_city:
                month = race_info["date"].strftime("%B") if race_info and race_info.get("date") else None
                explore_buttons(c_city, c_country, month)

        # ── Inline bucket list form ─────────────────────────────────────────
        if st.session_state.show_add_bl_form and not already_on_bl:
            with st.form("explorer_add_bl_form"):
                st.markdown("**Add to Bucket List**")
                priority_label = st.selectbox("Priority", list(PRIORITY_OPTS.keys()))
                bl_notes       = st.text_input("Notes (optional)")
                sv, cv_ = st.columns(2)
                if sv.form_submit_button("Add"):
                    try:
                        conn = get_connection()
                        cur  = conn.cursor()
                        cur.execute("SELECT id FROM bucket_list WHERE circuit_id = %s;", (sel_id,))
                        if cur.fetchone():
                            st.error("Already on your bucket list!")
                        else:
                            cur.execute(
                                "INSERT INTO bucket_list (circuit_id, priority, added_notes) VALUES (%s, %s, %s);",
                                (sel_id, PRIORITY_OPTS[priority_label], bl_notes.strip() or None)
                            )
                            conn.commit()
                            st.success(f"**{c_name}** added to your bucket list!")
                            st.session_state.show_add_bl_form = False
                        cur.close()
                        conn.close()
                        st.rerun()
                    except Exception as e:
                        st.error(f"Database error: {e}")
                if cv_.form_submit_button("Cancel"):
                    st.session_state.show_add_bl_form = False
                    st.rerun()

        st.markdown("---")

        # ── 4 Summary metrics ───────────────────────────────────────────────
        attended_visits = [v for v in visits if v["attended"]]
        rated_visits    = [v for v in visits if v["personal_rating"]]
        sections = [v["seating_section"] for v in visits if v["seating_section"]]
        tickets  = [v["ticket_type"]      for v in visits if v["ticket_type"]]

        avg_r    = round(sum(v["personal_rating"] for v in rated_visits) / len(rated_visits), 1) if rated_visits else None
        top_sec  = Counter(sections).most_common(1)[0][0] if sections else "—"
        top_tkt  = Counter(tickets).most_common(1)[0][0]  if tickets  else "—"

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Times Attended", len(attended_visits))
        with m2:
            st.caption("Avg Rating")
            st.markdown(rating_bar_html(avg_r, width_px=80), unsafe_allow_html=True)
        m3.metric("Fav Seat",   top_sec, help="Most-used seating section")
        m4.metric("Fav Ticket", top_tkt, help="Most-used ticket type")

        st.markdown("---")

        # ── Visit history table ─────────────────────────────────────────────
        st.markdown("**Your Visits**")

        if not visits:
            st.info("No visits logged for this circuit yet.")
        else:
            h_yr, h_trip, h_tkt, h_seat, h_rat, h_att, h_act = st.columns([1, 2.5, 2, 2, 2, 1, 2])
            h_yr.markdown("**Year**"); h_trip.markdown("**Trip**")
            h_tkt.markdown("**Ticket**"); h_seat.markdown("**Seat**")
            h_rat.markdown("**Rating**"); h_att.markdown("**Attended**"); h_act.markdown("**Actions**")
            st.markdown("---")

            for v in visits:
                c_yr, c_trip, c_tkt, c_seat, c_rat, c_att, c_act = st.columns([1, 2.5, 2, 2, 2, 1, 2])
                c_yr.write(str(v["race_year"]))
                c_trip.write(v["trip_name"])
                c_tkt.write(v["ticket_type"] or "—")
                c_seat.write(v["seating_section"] or "—")
                with c_rat:
                    st.markdown(rating_bar_html(v["personal_rating"], width_px=70), unsafe_allow_html=True)
                c_att.write("✅" if v["attended"] else "📋")

                be, bd = c_act.columns(2)
                if be.button("✏️", key=f"exp_edit_{v['visit_id']}", help="Edit"):
                    st.session_state.editing_visit_id_exp  = v["visit_id"]
                    st.session_state.deleting_visit_id_exp = None
                    st.rerun()
                if bd.button("🗑️", key=f"exp_del_{v['visit_id']}", help="Delete"):
                    st.session_state.deleting_visit_id_exp = v["visit_id"]
                    st.session_state.editing_visit_id_exp  = None
                    st.rerun()

                if v["personal_notes"]:
                    st.caption(f"  📝 {v['personal_notes']}")

                # Delete confirmation
                if st.session_state.deleting_visit_id_exp == v["visit_id"]:
                    st.warning(
                        f"Delete your **{v['race_year']} {c_name}** visit "
                        f"(trip: {v['trip_name']})? This cannot be undone."
                    )
                    cc, sc = st.columns(2)
                    if cc.button("🗑️ Yes, delete", key=f"conf_del_{v['visit_id']}"):
                        try:
                            conn = get_connection()
                            cur  = conn.cursor()
                            cur.execute("DELETE FROM circuit_visits WHERE id = %s;", (v["visit_id"],))
                            conn.commit(); cur.close(); conn.close()
                            st.success("Visit deleted.")
                            st.session_state.deleting_visit_id_exp = None
                            st.rerun()
                        except Exception as e:
                            st.error(f"Database error: {e}")
                    if sc.button("✖ Cancel", key=f"skip_del_{v['visit_id']}"):
                        st.session_state.deleting_visit_id_exp = None
                        st.rerun()


# ═══════════════════════════════════════════════════════════════════════════════
# SECTION 5 — INLINE EDIT FORM (shown when edit button clicked in visit table)
# ═══════════════════════════════════════════════════════════════════════════════

if st.session_state.editing_visit_id_exp is not None:
    edit_vid = st.session_state.editing_visit_id_exp

    conn = get_connection()
    cur  = conn.cursor()
    cur.execute(
        "SELECT trip_id, circuit_id, race_year, ticket_type, seating_section, "
        "personal_rating, personal_notes, attended FROM circuit_visits WHERE id = %s;",
        (edit_vid,)
    )
    vdata = cur.fetchone()
    cur.execute("SELECT id, trip_name, start_date FROM trips ORDER BY start_date DESC;")
    trips_raw = cur.fetchall()
    trips_map = {f"{r[1]} ({r[2].strftime('%b %d, %Y')})": r[0] for r in trips_raw}
    cur.execute("SELECT id, name, country FROM circuits ORDER BY name;")
    circuits_map = {f"{r[1]} ({r[2]})": r[0] for r in cur.fetchall()}
    cur.close(); conn.close()

    if vdata:
        e_tid, e_cid, e_year, e_ticket, e_seat, e_rating, e_notes, e_attended = vdata
        trip_labels = list(trips_map.keys()); trip_ids = list(trips_map.values())
        cir_labels  = list(circuits_map.keys()); cir_ids = list(circuits_map.values())
        def_trip = trip_labels[trip_ids.index(e_tid)]   if e_tid in trip_ids else trip_labels[0]
        def_cir  = cir_labels[cir_ids.index(e_cid)]     if e_cid in cir_ids  else cir_labels[0]
        RATING_OPTS = ["— (no rating)", "1 ⭐", "2 ⭐⭐", "3 ⭐⭐⭐", "4 ⭐⭐⭐⭐", "5 ⭐⭐⭐⭐⭐"]

        st.divider()
        st.subheader("✏️ Edit Visit")
        with st.form("explorer_edit_visit"):
            ct, cc_ = st.columns(2)
            new_trip = ct.selectbox("Trip *", trip_labels, index=trip_labels.index(def_trip))
            new_cir  = cc_.selectbox("Circuit *", cir_labels, index=cir_labels.index(def_cir))
            cy, ca, ctk = st.columns([1, 1, 2])
            new_year     = cy.number_input("Year *", min_value=1950, max_value=date.today().year + 2, value=int(e_year))
            new_attended = ca.checkbox("Attended?", value=bool(e_attended))
            new_ticket   = ctk.text_input("Ticket", value=e_ticket or "")
            cs2, cr2 = st.columns(2)
            new_seat   = cs2.text_input("Seat", value=e_seat or "")
            new_rating = cr2.selectbox("Rating", RATING_OPTS, index=e_rating if e_rating else 0)
            new_notes  = st.text_area("Notes", value=e_notes or "", height=80)
            sv2, cv2 = st.columns(2)
            if sv2.form_submit_button("💾 Save"):
                new_tid  = trips_map[new_trip]; new_cid2 = circuits_map[new_cir]
                new_rval = None if new_rating.startswith("—") else int(new_rating[0])
                conn = get_connection(); cur = conn.cursor()
                cur.execute(
                    "SELECT id FROM circuit_visits WHERE trip_id=%s AND circuit_id=%s AND race_year=%s AND id!=%s;",
                    (new_tid, new_cid2, int(new_year), edit_vid)
                )
                if cur.fetchone():
                    st.error("Duplicate visit already exists.")
                else:
                    cur.execute(
                        "UPDATE circuit_visits SET trip_id=%s,circuit_id=%s,race_year=%s,ticket_type=%s,"
                        "seating_section=%s,personal_rating=%s,personal_notes=%s,attended=%s WHERE id=%s;",
                        (new_tid, new_cid2, int(new_year), new_ticket.strip() or None,
                         new_seat.strip() or None, new_rval, new_notes.strip() or None, new_attended, edit_vid)
                    )
                    conn.commit()
                    st.success("Visit updated!")
                    st.session_state.editing_visit_id_exp = None
                    st.rerun()
                cur.close(); conn.close()
            if cv2.form_submit_button("✖ Cancel"):
                st.session_state.editing_visit_id_exp = None
                st.rerun()
