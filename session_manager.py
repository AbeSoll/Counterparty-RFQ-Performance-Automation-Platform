"""
session_manager.py — Multi-Day Session Persistence & History Manager
===================================================================
Manages saving, loading, listing, and rolling up pricing sessions
from data/sessions/{session_id}.json.
Zero pip dependencies (uses stdlib json + pathlib).
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

SESSIONS_DIR = Path(__file__).resolve().parent / "data" / "sessions"


class SessionManager:
    """Handles persistence and retrieval of daily RFQ pricing sessions."""

    def __init__(self, storage_dir: Optional[Path] = None):
        self.storage_dir = storage_dir or SESSIONS_DIR
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self._ensure_seed_sessions()

    def _get_path(self, session_id: str) -> Path:
        safe_id = re.sub(r'[^a-zA-Z0-9_\-]', '_', session_id)
        return self.storage_dir / f"{safe_id}.json"

    @staticmethod
    def _canonicalize_approved_cps(approved_cps: dict) -> dict:
        canonical_map = {
            "ANZ": "ANZ",
            "BNP": "BNP",
            "CITI": "CITI",
            "CITIBANK": "CITI",
            "CIMB": "CIMB/I",
            "CIMB/I": "CIMB/I",
            "CIMBI": "CIMB/I",
            "JPM": "JPM",
            "JP MORGAN": "JPM",
            "JPMORGAN": "JPM",
            "MACQ": "MACQ",
            "MACQUARIE": "MACQ",
            "MLIL": "MLIL",
            "BOFA": "MLIL",
            "BAML": "MLIL",
            "MERRILL": "MLIL",
            "MSCG": "MSCG",
            "MS": "MSCG",
            "MORGAN STANLEY": "MSCG",
            "SCB": "SCBB/S",
            "SCBB": "SCBB/S",
            "SCBB/S": "SCBB/S",
            "SCBBS": "SCBB/S",
            "SCB/S": "SCBB/S",
            "STANDARD CHARTERED": "SCBB/S",
            "TOTSA": "TOTSA",
            "TOTAL": "TOTSA",
            "TOTALENERGIES": "TOTSA",
            "NATIXIS": "NATIXIS",
            "ENGIE": "ENGIE",
            "SUMI": "SUMI",
            "SUMITOMO": "SUMI",
            "MERC": "MERC",
            "MERCURIA": "MERC",
            "ICBC": "ICBC",
        }
        clean_dict = {}
        for raw_k, v in (approved_cps or {}).items():
            if not isinstance(v, dict):
                continue
            k_clean = str(raw_k).strip().upper()
            canonical_name = canonical_map.get(k_clean, k_clean)
            v_copy = dict(v)
            v_copy["cp_name"] = canonical_name
            clean_dict[canonical_name] = v_copy
        return clean_dict

    def save_session(self, session_dict: dict, approved_cps: dict) -> Path:
        """Persist a session's config and approved counterparty quotes."""
        session_id = session_dict.get("session_id") or datetime.now().strftime("%Y%m%d-AM")
        file_path = self._get_path(session_id)

        clean_cps = self._canonicalize_approved_cps(approved_cps)
        data = {
            "session": session_dict,
            "approved_cps": clean_cps,
            "saved_at": datetime.now().isoformat(),
        }

        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, default=str)

        return file_path

    def load_session(self, session_id: str) -> Optional[dict]:
        """Load a session's data by session_id."""
        file_path = self._get_path(session_id)
        if not file_path.exists():
            return None

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if "approved_cps" in data and isinstance(data["approved_cps"], dict):
                data["approved_cps"] = self._canonicalize_approved_cps(data["approved_cps"])
            return data
        except Exception:
            return None

    def list_sessions(self) -> List[dict]:
        """Return a sorted list of all available sessions with summary statistics."""
        sessions = []
        for file_path in self.storage_dir.glob("*.json"):
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                sess = data.get("session", {})
                cps = data.get("approved_cps", {})

                sessions.append({
                    "session_id": sess.get("session_id", file_path.stem),
                    "date": sess.get("date", ""),
                    "session_type": sess.get("session_type", "AM"),
                    "commodity": sess.get("commodity", "Brent (CO1)"),
                    "rfq_t": sess.get("rfq_t", ""),
                    "tenor_count": len(sess.get("tenors", [])),
                    "approved_count": len(cps),
                    "saved_at": data.get("saved_at", ""),
                })
            except Exception:
                continue

        # Sort descending by date and session_id
        sessions.sort(key=lambda x: (x.get("date", ""), x.get("session_id", "")), reverse=True)
        return sessions

    def delete_session(self, session_id: str) -> bool:
        """Delete a saved session."""
        file_path = self._get_path(session_id)
        if file_path.exists():
            file_path.unlink()
            return True
        return False

    def get_monthly_sessions(self, month_str: str) -> Dict[str, dict]:
        """
        Get all sessions belonging to a specific month (e.g. '2026-08' or 'Aug_26').
        Returns {session_id: full_session_data}
        """
        # Normalize month string (e.g., '2026-08' or 'Aug_26' or '202608')
        clean_month = month_str.replace("_", "").replace("-", "")
        if len(clean_month) == 6 and clean_month.isdigit():
            # YYYYMM format
            target_prefix = f"{clean_month[:4]}-{clean_month[4:]}"
        else:
            target_prefix = month_str

        monthly = {}
        for s in self.list_sessions():
            s_date = s.get("date", "")
            if s_date.startswith(target_prefix) or clean_month in s.get("session_id", ""):
                full = self.load_session(s["session_id"])
                if full:
                    monthly[s["session_id"]] = full

        return monthly

    def get_monthly_cumulative_metrics(self, month_str: str) -> Dict[str, Any]:
        """
        Compute cumulative monthly performance analytics across all sessions in month_str.
        Returns aggregated stats, average deltas vs BBG, speed in minutes, win rates, and ranking.
        """
        monthly_sessions = self.get_monthly_sessions(month_str)
        if not monthly_sessions:
            return {
                "month": month_str,
                "session_count": 0,
                "sessions": [],
                "rankings": [],
                "cp_metrics": {},
                "summary": {
                    "total_sessions": 0,
                    "total_structures": 0,
                    "active_cps_count": 0,
                    "avg_market_delta_bbg": 0.0,
                    "avg_market_speed_mins": 0.0,
                }
            }

        # Canonical CP List
        ALL_CPS = [
            "ANZ", "BNP", "CITI", "CIMB/I", "JPM", "MACQ", "MLIL",
            "MSCG", "SCBB/S", "TOTSA", "NATIXIS", "ENGIE", "SUMI", "MERC", "ICBC"
        ]

        cp_accum: Dict[str, dict] = {
            cp: {
                "cp_name": cp,
                "sessions_participated": 0,
                "total_quotes": 0,
                "delta_bbg_list": [],
                "delta_best_list": [],
                "speed_minutes_list": [],
                "best_quote_count": 0,
                "total_structures_quoted": 0,
            }
            for cp in ALL_CPS
        }

        total_structures = 0
        session_list = []

        for sess_id, s_data in monthly_sessions.items():
            sess = s_data.get("session", {})
            approved_cps = s_data.get("approved_cps", {})
            bbg_benchmarks = sess.get("bbg_benchmarks", {}) or {}
            rfq_t_str = sess.get("rfq_t", "")
            s_date = sess.get("date", "")

            session_list.append({
                "session_id": sess_id,
                "date": s_date,
                "session_type": sess.get("session_type", "AM"),
                "approved_count": len(approved_cps),
            })

            # Identify active counterparties in this session
            for cp_name, cp_dict in approved_cps.items():
                canon = self._canonicalize_approved_cps({cp_name: cp_dict})
                for c_name in canon.keys():
                    if c_name in cp_accum:
                        cp_accum[c_name]["sessions_participated"] += 1

            # Parse RFQ.T
            rfq_t_dt = None
            if rfq_t_str:
                for fmt in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
                    try:
                        rfq_t_dt = datetime.strptime(rfq_t_str.strip(), fmt)
                        break
                    except ValueError:
                        pass

            # Gather quotes per structure block in this session
            # Structure key: f"{tenor}|{band}"
            structures_in_session: Dict[str, dict] = {}
            for cp_name, cp_dict in approved_cps.items():
                canon_dict = self._canonicalize_approved_cps({cp_name: cp_dict})
                for c_name, c_data in canon_dict.items():
                    quotes = c_data.get("quotes", [])
                    rfq_a_str = str(c_data.get("rfq_a", ""))

                    # Compute responsiveness in minutes
                    speed_mins = None
                    if rfq_a_str:
                        rfq_a_dt = None
                        t_part = rfq_a_str.split("T")[-1].split(".")[0].strip()
                        for fmt in ("%H:%M:%S", "%H:%M"):
                            try:
                                rfq_a_dt = datetime.strptime(t_part, fmt)
                                break
                            except ValueError:
                                pass
                        if rfq_a_dt and rfq_t_dt:
                            diff_sec = (rfq_a_dt - rfq_t_dt).total_seconds()
                            if diff_sec < 0:
                                diff_sec += 86400 # handle day rollover
                            speed_mins = diff_sec / 60.0

                    for q in quotes:
                        tenor = q.get("tenor", "").strip()
                        band = str(q.get("band", "")).strip()
                        prem = float(q.get("premium", 0.0) or 0.0)
                        if not tenor or prem <= 0:
                            continue

                        s_key = f"{tenor}|{band}"
                        if s_key not in structures_in_session:
                            structures_in_session[s_key] = []
                        structures_in_session[s_key].append({
                            "cp_name": c_name,
                            "premium": prem,
                            "swap_ref": float(q.get("swap_ref", 0.0) or 0.0),
                            "speed_mins": speed_mins,
                        })

            total_structures += len(structures_in_session)

            # Evaluate each structure block
            for s_key, quote_list in structures_in_session.items():
                if not quote_list:
                    continue

                bbg_quote = bbg_benchmarks.get(s_key, {})
                bbg_prem = float(bbg_quote.get("premium", 0.0) or 0.0)

                # Find best (lowest) premium in the structure
                valid_prems = [q["premium"] for q in quote_list if q["premium"] > 0]
                best_prem = min(valid_prems) if valid_prems else 0.0

                for q in quote_list:
                    c_name = q["cp_name"]
                    prem = q["premium"]
                    if c_name not in cp_accum:
                        continue

                    cp_accum[c_name]["total_quotes"] += 1
                    cp_accum[c_name]["total_structures_quoted"] += 1

                    # Delta BBG
                    if bbg_prem > 0 and prem > 0:
                        delta_bbg = prem - bbg_prem
                        cp_accum[c_name]["delta_bbg_list"].append(delta_bbg)

                    # Delta Best
                    if best_prem > 0 and prem > 0:
                        delta_best = prem - best_prem
                        cp_accum[c_name]["delta_best_list"].append(delta_best)
                        if abs(prem - best_prem) < 1e-4:
                            cp_accum[c_name]["best_quote_count"] += 1

                    # Speed
                    if q.get("speed_mins") is not None:
                        cp_accum[c_name]["speed_minutes_list"].append(q["speed_mins"])

        # Finalize CP Metrics
        rankings = []
        all_delta_bbg = []
        all_speeds = []

        for cp, data in cp_accum.items():
            tot_quotes = data["total_quotes"]
            d_bbg = data["delta_bbg_list"]
            d_best = data["delta_best_list"]
            speeds = data["speed_minutes_list"]
            b_count = data["best_quote_count"]
            tot_structs = data["total_structures_quoted"]

            avg_delta_bbg = round(sum(d_bbg) / len(d_bbg), 4) if d_bbg else None
            avg_delta_best = round(sum(d_best) / len(d_best), 4) if d_best else None
            avg_speed = round(sum(speeds) / len(speeds), 2) if speeds else None
            win_rate = round((b_count / tot_structs) * 100.0, 1) if tot_structs > 0 else 0.0

            if avg_delta_bbg is not None:
                all_delta_bbg.append(avg_delta_bbg)
            if avg_speed is not None:
                all_speeds.append(avg_speed)

            # Score for ranking: Lower Delta BBG is better, faster speed is better, higher win rate is better
            # If no quotes, score is worst
            has_activity = tot_quotes > 0
            composite_score = 999.0
            if has_activity:
                d_score = (avg_delta_bbg if avg_delta_bbg is not None else 1.0) * 10.0
                s_score = (avg_speed if avg_speed is not None else 30.0) * 0.1
                w_score = (100.0 - win_rate) * 0.1
                composite_score = d_score + s_score + w_score

            tier = "Inactive"
            if has_activity:
                if (avg_delta_bbg is not None and avg_delta_bbg <= 0.05) or win_rate >= 50.0:
                    tier = "Tier 1 (Leader)"
                elif (avg_delta_bbg is not None and avg_delta_bbg <= 0.20) or win_rate >= 20.0:
                    tier = "Tier 2 (Competitive)"
                else:
                    tier = "Tier 3 (Follower)"

            rankings.append({
                "cp_name": cp,
                "has_activity": has_activity,
                "sessions_participated": data["sessions_participated"],
                "total_quotes": tot_quotes,
                "avg_delta_bbg": avg_delta_bbg,
                "avg_delta_best": avg_delta_best,
                "avg_speed_minutes": avg_speed,
                "best_quote_count": b_count,
                "win_rate_pct": win_rate,
                "insight_score": 1.0,
            })

        # Exact Live_Summary (Sheet 4) 4-Pillar Weighted Ranking Algorithm
        active_cps = [r for r in rankings if r["has_activity"]]
        inactive_cps = [r for r in rankings if not r["has_activity"]]

        def _rank_eq(items: List[tuple[str, Optional[float]]], ascending: bool = True) -> Dict[str, int]:
            valid = [(cp, val) for cp, val in items if val is not None]
            if not valid:
                return {cp: len(items) for cp, _ in items}
            valid.sort(key=lambda x: x[1] if ascending else -x[1])
            res = {}
            for idx, (cp, val) in enumerate(valid):
                if idx > 0 and val == valid[idx - 1][1]:
                    res[cp] = res[valid[idx - 1][0]]
                else:
                    res[cp] = idx + 1
            for cp, val in items:
                if val is None:
                    res[cp] = len(valid) + 1
            return res

        if active_cps:
            ranks_bbg = _rank_eq([(r["cp_name"], r["avg_delta_bbg"]) for r in active_cps], ascending=True)
            ranks_best = _rank_eq([(r["cp_name"], r["avg_delta_best"]) for r in active_cps], ascending=True)
            ranks_resp = _rank_eq([(r["cp_name"], r["avg_speed_minutes"]) for r in active_cps], ascending=True)
            ranks_insight = _rank_eq([(r["cp_name"], r["insight_score"]) for r in active_cps], ascending=False)

            for r in active_cps:
                cp = r["cp_name"]
                r["rank_bbg"] = ranks_bbg.get(cp, len(active_cps))
                r["rank_best"] = ranks_best.get(cp, len(active_cps))
                r["rank_resp"] = ranks_resp.get(cp, len(active_cps))
                r["rank_insight"] = ranks_insight.get(cp, 1)

                # Weights strictly matching Live_Summary: S92=0.25, S93=0.25, S94=0.40, S95=0.10
                score = (0.25 * r["rank_bbg"]) + (0.25 * r["rank_best"]) + (0.40 * r["rank_resp"]) + (0.10 * r["rank_insight"])
                r["weighted_score"] = round(score, 2)

                # Performance tier based on score
                if r["weighted_score"] <= 3.0:
                    r["performance_tier"] = "Tier 1 (Leader)"
                elif r["weighted_score"] <= 7.0:
                    r["performance_tier"] = "Tier 2 (Competitive)"
                else:
                    r["performance_tier"] = "Tier 3 (Follower)"

            # Overall rank across active CPs (lowest score is Rank 1)
            final_ranks = _rank_eq([(r["cp_name"], r["weighted_score"]) for r in active_cps], ascending=True)
            for r in active_cps:
                r["rank"] = final_ranks.get(r["cp_name"], 1)

            # Sort active rankings ascending by final rank
            active_cps.sort(key=lambda x: (x["rank"], x["weighted_score"]))

        for r in inactive_cps:
            r["rank"] = "-"
            r["rank_bbg"] = "-"
            r["rank_best"] = "-"
            r["rank_resp"] = "-"
            r["rank_insight"] = "-"
            r["weighted_score"] = "-"
            r["performance_tier"] = "Inactive"

        rankings = active_cps + inactive_cps

        # Sort sessions by date
        session_list.sort(key=lambda x: (x.get("date", ""), x.get("session_id", "")))

        return {
            "month": month_str,
            "session_count": len(monthly_sessions),
            "sessions": session_list,
            "rankings": rankings,
            "summary": {
                "total_sessions": len(monthly_sessions),
                "total_structures": total_structures,
                "active_cps_count": len([r for r in rankings if r["has_activity"]]),
                "avg_market_delta_bbg": round(sum(all_delta_bbg) / len(all_delta_bbg), 4) if all_delta_bbg else 0.0,
                "avg_market_speed_mins": round(sum(all_speeds) / len(all_speeds), 2) if all_speeds else 0.0,
            }
        }

    def _ensure_seed_sessions(self):
        """If storage directory is empty, ingest real dated sessions from the master Excel workbook."""
        existing = list(self.storage_dir.glob("*.json"))
        if not existing:
            try:
                from excel_reader import RFQExcelReader
                reader = RFQExcelReader()
                reader.ingest_all_dated_sheets()
            except Exception as e:
                pass
