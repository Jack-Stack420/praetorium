"""When the coding agents deserve an alert. AgentMonitor feeds it; the window shows what comes out.

Each method returns alerts as (title, text, short text for a tray notification). Only things that
happen while the Hub is open alert, each once:
- a run that failed or stopped without finishing (not one you stopped yourself),
- a run in progress for longer than the long-run setting,
- a limit refusal, Claude Code's token budget (off unless set), Codex's plan percentages.
A setting of 0 turns that alert off.
"""
import datetime as dt
import os

AGENT_KEYS = {"Claude Code": "claude", "Codex": "codex"}
QUIET_RESULTS = ("ok", "stopped by you")
LIMIT_NAMES = {"five_hour": "5-hour limit", "seven_day": "weekly limit", "primary": "5-hour limit",
               "secondary": "weekly limit"}
WINDOW_NAMES = {300: "5-hour", 10080: "weekly"}
NOT_IN_PROGRESS = ("closed", "idle", "quiet")
SAME_REFUSAL = 600  # a refusal without a reset time isn't repeated for this long
SAME_WINDOW = 600  # logged reset times this close belong to the same limit window


def _clock(t):
    return dt.datetime.fromtimestamp(t).strftime("%H:%M" if t - dt.datetime.now().timestamp() < 86400 else
                                                 "%d %b %H:%M")


def _folder(project):
    return os.path.basename((project or "").rstrip("\\/")) or project or "unknown folder"


def _alert(title, short, more=""):
    return title, f"{short}\n\n{more}" if more else short, short


def _where(item):
    return f"Folder: {item['project'] or '-'}\nSession: {item['session'][:8]}"


class AgentAlerts:
    def __init__(self, settings):
        self.settings = settings
        self._refusal_times = []  # (agent, time) of every refusal seen, alerted or not
        self._refused = {}  # (agent, limit, resets_at) -> time of the alert
        self._long = set()  # (agent, session, run start)
        self._budget_until = 0.0
        self._limits = {}  # window minutes -> (resets_at, level alerted)

    def configure(self, settings):
        """New numbers start the alerts they belong to over; the others stay as they are."""
        old, self.settings = self.settings, settings

        def changed(key):
            return old.get(key, 0) != settings.get(key, 0)

        for agent, short in AGENT_KEYS.items():
            if changed(f"{short}_long_run_minutes"):
                self._long = {key for key in self._long if key[0] != agent}
        if changed("claude_token_budget"):
            self._budget_until = 0.0
        if changed("codex_limit_warn_pct") or changed("codex_limit_high_pct"):
            self._limits = {}

    def refusal(self, info):
        agent, at = info["agent"], info["time"]
        self._refusal_times.append((agent, at))
        key = (agent, info["limit"] or info["error"], info["resets_at"])
        last = self._refused.get(key)
        if last is not None and (info["resets_at"] or at - last < SAME_REFUSAL):
            return []
        self._refused[key] = at
        what = LIMIT_NAMES.get(info["limit"], info["limit"] or info["error"])
        short = f"{agent} refused a request: {what} reached."
        if info["resets_at"]:
            short += f" It resets at {_clock(info['resets_at'])}."
        return [_alert(f"{agent} limit reached", short)]

    def run_ended(self, run):
        """Call after refusal() for the same moment: a refused run alerts as a refusal only."""
        result = run["result"]
        if result in QUIET_RESULTS or any(a == run["agent"] and abs(t - run["end"]) < 2
                                          for a, t in self._refusal_times):
            return []
        failed = result.startswith("error")
        minutes, seconds = divmod(int(run["duration"]), 60)
        short = (f"{_folder(run['project'])}: a run {'failed' if failed else 'stopped without finishing'} "
                 f"after {minutes}:{seconds:02d} ({result}).")
        return [_alert(f"{run['agent']} run {'failed' if failed else 'stopped'}", short, _where(run))]

    def long_runs(self, sessions, now):
        found = []
        for s in sessions:
            limit = self.settings.get(f"{AGENT_KEYS[s['agent']]}_long_run_minutes", 0)
            if (not limit or s["run_start"] is None or not s["watched"] or s["state"] in NOT_IN_PROGRESS
                    or now - s["run_start"] < limit * 60):
                continue
            key = (s["agent"], s["session"], s["run_start"])
            if key in self._long:
                continue
            self._long.add(key)
            short = (f"{_folder(s['project'])}: a run has been going for {int((now - s['run_start']) // 60)} "
                     f"min (the alert is set at {limit:g} min).")
            found.append(_alert(f"{s['agent']} long run", short, _where(s)))
        return found

    def budget(self, window, tokens, now):
        """window: (start, end) of the current 5-hour window or None; tokens: its sums."""
        budget = self.settings.get("claude_token_budget", 0)
        used = sum(n for key, n in tokens.items() if key != "cache_read")
        if not budget or not window or used < budget or now < self._budget_until:
            return []
        self._budget_until = window[1]
        short = (f"This 5-hour window has used {used:,} tokens, over your budget of {int(budget):,} "
                 f"(cache reads not counted).")
        return [_alert("Claude Code token budget", short, f"The window ends about {_clock(window[1])} (estimate).")]

    def limits(self, limits, now):
        """Codex's plan percentages from a new log reading."""
        found = []
        warn = self.settings.get("codex_limit_warn_pct", 0)
        high = self.settings.get("codex_limit_high_pct", 0)
        for w in limits["windows"]:
            resets = w["resets_at"]
            if resets and resets <= now:
                continue
            level = high if high and w["used"] >= high else warn if warn and w["used"] >= warn else 0
            if not level:
                continue
            last = self._limits.get(w["minutes"])
            if last and abs((resets or 0) - last[0]) < SAME_WINDOW and level <= last[1]:
                continue
            self._limits[w["minutes"]] = (resets or 0, level)
            name = WINDOW_NAMES.get(w["minutes"], f"{w['minutes']}-minute")
            short = (f"Codex's {name} limit is {w['used']:.0f}% used (alert at {level:g}%), as of "
                     f"{_clock(limits['time'])}.")
            if resets:
                short += f" It resets {_clock(resets)}."
            found.append(_alert(f"Codex {name} limit at {w['used']:.0f}%", short))
        return found
