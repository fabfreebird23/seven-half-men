"""The rulebook, as prose.

Kept as data rather than baked into app.py so the league has one file to argue
with. Every number that also drives the engine is pulled from config, so the
rulebook cannot drift from what the code actually does.

Each section is (anchor, title, standfirst, [blocks]). A block is one of:
    ("p",     text)
    ("list",  [item, ...])
    ("table", [headers], [[cells], ...])
    ("note",  text)          - a dashed callout
    ("worked", title, [(label, value, detail), ...])   - a worked example
"""
from __future__ import annotations

from typing import List, Tuple

from . import config, pot


def _n(path, default=None):
    cur = config.load()
    for k in path.split("."):
        cur = (cur or {}).get(k, {})
    return cur if cur not in ({}, None) else default


def _prem() -> int:
    return int(config.keeper_rules().get("rookie_draft_premium_round", 5))


def _ord(n: int) -> str:
    return "%d%s" % (n, {1: "st", 2: "nd", 3: "rd"}.get(n % 10 if n % 100 not in (11, 12, 13) else 0, "th"))


def sections() -> List[tuple]:
    kr = config.keeper_rules()
    fr = config.franchise_rules()
    tr = config.taxi_rules()
    ab = config.faab_rules()
    lr = config.lottery_rules()
    lg = config.league()
    rs = config.roster()
    vet = int(config.drafts()["veteran_rounds"])
    vet1 = config.veteran_rounds(int(lg["first_season"]))
    rook = config.rookie_rounds()
    last = config.keeper_rounds()      # of the draft keepers are paid for in
    total = int(kr["total"])

    return [

("shape", "The shape of it", "Eight teams, PPR, and a keeper system with three extra layers.", [
 ("table", ["", ""], [
   ["Teams", "%d" % lg["teams"]],
   ["Scoring", "PPR"],
   ["Starters", " · ".join(rs["starters"]) + "  (%d)" % len(rs["starters"])],
   ["Bench", str(rs["bench"])],
   ["IR", str(rs["ir"])],
   ["Taxi", "%d" % int(tr["slots"])],
   ["Waivers", "FAAB, $%d for the season" % int(ab["budget"])],
   ["Playoffs", "%d teams, from week %d" % (lg["playoff_teams"], lg["playoff_week_start"])],
   ["Chase bracket", "the other four, weeks %s" % ", ".join(str(w) for w in lg["chase_weeks"])],
 ]),
 ("p", "Your active roster is <b>%d</b> — %d starters and %d bench — plus one IR slot and "
       "%d taxi slots that sit outside it." % (
        config.active_roster_size(), len(rs["starters"]), rs["bench"], int(tr["slots"]))),
]),

("year-one", "Season one is different", "Nobody has held anyone yet, so 2026 runs on its own rules.", [
 ("list", [
   "<b>No keepers.</b> Everyone starts empty. Every clock starts at zero <em>after</em> this season.",
   "<b>Two drafts — for the last time.</b> The rookie draft (%d rounds) runs first, then the "
   "veteran draft. From %d it is one board: see below." % (rook, config.consolidated_from()),
   "<b>The veteran draft is %d rounds this year, not %d.</b> See the note below — it is the one "
   "deliberate year-one change." % (vet1, vet),
   "<b>Both orders are drawn flat at random.</b> There are no standings to weight a drum with. "
   "The draw is seeded and reproducible so it can be run in front of everyone.",
   "<b>Taxi squads are live from day one, and year one fills them by rule.</b> Both of your "
   "rookie-draft picks go onto taxi <em>before</em> the veteran draft starts. Their two-year "
   "clocks start now. Promote one later and you are one deep on a %d-man roster, so you cut a "
   "pick to do it &mdash; the choice is still yours, it just has a price."
   % config.active_roster_size(),
   "<b>The pot pays out from the start.</b> The %d Chase winner gets the first $%d of the FAAB "
   "pot and %d%% of anything above it." % (int(lg["season"]), _cap(), _ov()["chase"]),
 ]),
 ("note", "<b>Why %d rounds.</b> Your active roster is %d and taxi holds %d rookies without "
          "counting against it. Both rookie-draft picks go to <b>taxi before the veteran draft "
          "starts</b>, so the board begins empty and %d rounds fills it exactly \u2014 nobody "
          "ends the night a player short or a player over."
          % (vet1, config.active_roster_size(), int(tr["slots"]), vet1)),
 ("note", "It was one round shorter for a while, so that %d picks plus %d rookies came to one "
          "under the roster and <em>forced</em> a promote-or-stash choice. Parking both rookies "
          "by rule removes that, and it should: the choice survives, it just has a price. "
          "Promote a rookie and you are %d deep on a %d-man roster, so you cut your last pick to "
          "do it. A price you can see beats a round count nobody can."
          % (vet1 - 1, rook, config.active_roster_size() + 1, config.active_roster_size())),
]),

("one-draft", "From %d: one draft" % config.consolidated_from(),
 "Passed 30 August 2026. Nothing here changes anything about the 2026 season.", [
 ("list", [
   "<b>One board, %d rounds, every player on it.</b> The rookie draft and the veteran draft "
   "become a single draft." % int(config.drafts().get("consolidated_rounds") or 16),
   "<b>It is a snake.</b> Slot 1 picks first in round 1 and last in round 2, and so on down. "
   "Decided 28 December 2026.",
   "<b>There is no roster limit on draft day.</b> You make every pick you hold, and that can "
   "leave you over the roster size. Sleeper then blocks your other roster moves until you drop "
   "enough players. Decided 28 December 2026.",
   "<b>Nobody is required to take a rookie.</b> That is the point of it. Two rookies currently "
   "arrive free because they come off a board that costs no veteran capital; on one board they "
   "cost a real pick. A rookie stops being an entitlement and starts being a decision.",
   "<b>A kept rookie costs the round you drafted him in.</b> On the <em>normal</em> keeper path "
   "only. The R%d premium exists because a rookie-draft pick had no round to point at — give him "
   "a real round and we use it. Take a rookie in the 12th and he keeps at R12." % _prem(),
   "<b>Rookie-designated keepers are untouched.</b> Two slots, your last rounds, no clock, "
   "exactly as written today.",
   "<b>The R%d premium becomes a legacy price.</b> It survives only for the sixteen players "
   "taken in the 2026 rookie draft, then retires itself. A drop does not change it: claim one of "
   "the sixteen off waivers and he costs you R%d, whichever round of the rookie draft he went "
   "in. A 1st-round <em>rookie</em> pick was never a 1st-round pick on this board."
   % (_prem(), _prem()),
   "<b>Winning the Chase costs you lottery balls.</b> Weeks %s stop being a lap of honour: the "
   "money is real and so is the price." % "–".join(
       str(w) for w in (lg["chase_weeks"][0], lg["chase_weeks"][-1])),
 ]),
]),

("keepers", "Keepers", "Five a year: three regular, two rookie. Keeping a player costs you the "
                       "draft pick in the round assigned to him.", [
 ("p", "At the end of each season you keep <b>%d</b> players. Everyone else goes back into the "
       "pool for next year's veteran draft. Keep a player at a 3rd and you give up your "
       "3rd-round pick that year." % total),
 ("p", "The price climbs the longer you hold someone, and after three years he is gone unless "
       "you franchise him."),
 ("table", ["Year you've held him", "What he costs"], [
   ["1st year", "the round you drafted him — or his current ADP round, whichever is <b>cheaper</b>"],
   ["2nd year", "your draft round minus %d — or ADP, whichever is <b>cheaper</b>" % int(kr["year2_bump"])],
   ["3rd year", "ADP. No choice."],
   ["4th year", "gone, unless you franchise him"],
 ]),
 ("note", "<b>Cheaper always means the later round.</b> Round 1 is the most expensive pick on the "
          "board and round %d the least. A 12th-rounder is cheap; a 2nd-rounder is not." % last),
 ("p", "ADP is average draft position — where the fantasy world says he would go in a normal "
       "draft. It is the market price, and the dashboard pulls a daily consensus of it."),
 ("note", "<b>ADP is relief from the ladder, never a discount below what he cost you.</b> You "
          "may take the market price in years one and two when it beats the ladder — that is "
          "the point of it, and it stops the year-two bump running away from a player the "
          "market has cooled on. What it cannot do is price him <em>later</em> than the round "
          "you drafted him in. Draft a man in the 9th and he is a 9th-round keeper; a quiet "
          "season does not turn him into a 14th. The late rounds belong to two things only — a "
          "rookie-designated keeper, and a player who was never drafted in this league at all."),
 ("worked", "A 9th-rounder the market cooled on", [
   ("You draft him", "R9", "round 9 of the veteran draft"),
   ("Market now", "R14", "he had a quiet year and the consensus dropped him"),
   ("Year 1", "R9", "what he cost. ADP cannot take him past it."),
   ("Year 2", "R9", "the ladder says R6; ADP pulls that back to R9 and stops there"),
 ]),
 ("worked", "What that looks like on a late-round hit", [
   ("You draft him", "R12", "round 12 of the veteran draft"),
   ("Year 1", "R12", "his draft round beats his ADP, so you pay R12"),
   ("Year 2", "R9", "12 minus 3. The market has him at R3, so ADP does not help — the ladder is "
                    "already the cheaper of the two"),
   ("Year 3", "R3", "ADP only. No choice, no discount."),
   ("Year 4", "gone", "unless he is your franchise player"),
   ("Banked", "+15 rounds", "over the full three-year run"),
 ]),
 ("note", "<b>Year three never makes you money.</b> It prices at the market by definition, so the "
          "surplus is always exactly zero. Every round of profit you will ever make out of a "
          "keeper comes from years one and two. That is worth knowing before you spend a slot."),
 ("p", "There are <b>no position caps</b>. Five quarterbacks is legal, if that is the hand you "
       "want to play."),
]),

("premium", "What a rookie-draft pick costs to keep", "He never had a veteran draft round, so "
                                                     "there is nothing to price him against. R%d "
                                                     "stands in for one." % _prem(), [
 ("p", "Everything above prices a keeper off the round you drafted him in. A player who came into "
       "the league through the <b>rookie draft</b> has no such round — so his first regular-keeper "
       "year is a flat <b>R%d</b>. No ADP option, no cheaper-of choice, no discount for having "
       "taken him at 2.08 instead of 1.01." % _prem()),
 ("table", ["How he got here", "Year 1 regular-keeper cost"], [
   ["Rookie-draft pick, kept straight into a regular slot", "<b>R%d</b>" % _prem()],
   ["Rookie-draft pick, promoted off taxi into a regular slot", "<b>R%d</b>" % _prem()],
   ["Rookie keeper moved into a regular slot (one-way)", "<b>R%d</b>" % _prem()],
   ["Rookie-draft pick, dropped, then claimed off waivers",
    "<b>R%d</b> — a drop does not wipe a price. In a <b>regular</b> slot, not a rookie one" % _prem()],
   ["Rookie-draft pick who went back to the pool and was redrafted",
    "his real veteran round — the clock reset, he is an ordinary pick again"],
   ["Undrafted, picked up on waivers", "your last available round. No premium, no provenance."],
 ]),
 ("note", "<b>R%d is a property of the holding stretch, not of the player.</b> Let him go back "
          "into the pool and whoever takes him in the veteran draft has an ordinary keeper at an "
          "ordinary round. That is also true if you are the one who redrafts him." % _prem()),
 ("worked", "The ladder, once the premium is the anchor", [
   ("Year 1", "R%d" % _prem(), "flat. The market is not consulted."),
   ("Year 2", "R%d" % max(1, _prem() - 3), "%d minus 3 — and the cheaper-of option is back on, so "
                                           "if the market has him later than R%d you pay that "
                                           "instead" % (_prem(), max(1, _prem() - 3))),
   ("Year 3", "ADP", "the market, no choice, same as anybody else"),
   ("Year 4", "the wall", "franchise slot only"),
 ]),
 ("note", "<b>Year one is the only flat year.</b> From year two the ordinary ladder resumes and "
          "the cheaper-of option comes back — which matters, because a rookie-draft pick who has "
          "not worked out is an R%d in year two and you will want the market price instead."
          % max(1, _prem() - 3)),
 ("p", "The premium still has to land on a pick you own. If your %s is gone it snaps <b>up</b> to "
       "the nearest earlier round you hold — a 4th, a 3rd, whatever exists. Never down." % _ord(_prem())),
 ("note", "Taxi time does not advance the clock. A player stashed two years and then promoted is "
          "in <b>year one</b> at R%d, not year three. The clock starts when he joins the active "
          "roster." % _prem()),
]),

("owning", "You have to own the pick", "A keeper lands on a round you actually hold.", [
 ("p", "If the round his price lands on has been traded away, he does not disappear — he "
       "<b>bumps up</b> to the next-earliest round you still own. That costs you a more valuable "
       "pick, which is the point: trading picks away has a price."),
 ("worked", "Bumping", [
   ("His price", "R7", "year one at the round you drafted him"),
   ("Your R7", "traded", "it went out in a deal in October"),
   ("What he costs", "R6", "the next-earliest round you still hold"),
 ]),
 ("list", [
   "Each keeper uses up one pick. Two can cost the same round <b>only if you own two picks in "
   "it</b>: hold two 9ths and both stay at R9. With one 9th, the second bumps up to the "
   "next-earliest round you still own.",
   "Hold two picks in a round and keep one player there, and you lose the <b>later</b> of the "
   "two, whoever it came from. With three picks and two keepers, the two latest go. Which pick is "
   "later depends on the draft slots, so it is settled when they are. Decided 28 December 2026.",
   "Allocation runs most-expensive-first, so a stud is never pushed off his own round by a "
   "late-round flier — the cheap keeper is the one that moves.",
   "If you have traded so much that there is nothing left to land on, he is not keepable.",
 ]),
 ("note", "<b>The price travels with the player on a trade.</b> An R7 keeper stays an R7 keeper "
          "for whoever acquires him — the bump is worked out fresh for the new owner against the "
          "picks <em>they</em> hold. So a keeper is quietly worth more to a team that still owns "
          "his cost round, which is a real thing to price into a deal."),
]),

("rookies", "Rookie keepers", "Two of your five slots are reserved for rookies you drafted "
                              "yourself. They are the best assets in the league.", [
 ("list", [
   "They cost your <b>last picks</b> — R%d, then R%d in %d. Effectively free. "
   "\"Last\" means the last rounds of the draft you are keeping him into, however long that is."
   % (last, last - 1, int(lg["season"]) + 1),
   "<b>No three-year clock.</b> You keep them for their whole career.",
   "You must have <b>drafted</b> him in his actual NFL rookie season and held him the entire "
   "time. Trade him off your active roster and the status is gone forever.",
 ]),
 ("p", "The rookie draft is %d rounds — %d picks. A fantasy-relevant NFL class is closer to "
       "thirty, so every year a dozen-plus real rookies reach the veteran draft or the waiver "
       "wire. The rule has to say what happens to them, and it does: <b>any NFL rookie you "
       "drafted, in either draft. Not a waiver pickup.</b>" % (rook, rook * int(lg["teams"]))),
 ("table", ["How you got him", "Rookie keeper?"], [
   ["Taken in the rookie draft", "<b>Yes</b> — the obvious case"],
   ["Taken in the veteran draft, still an NFL rookie",
    "<b>Yes</b> — 16 rookie picks cannot cover a class, so this is not an accident of timing"],
   ["Won on waivers or FAAB in his rookie year",
    "<b>No</b> — a normal keeper on the three-year clock"],
   ["Drafted, dropped, then claimed",
    "<b>No</b> — a drop ends it for everyone, including whoever drafted him. He is a normal "
    "keeper at the price he already carried"],
   ["Traded to you off an active roster", "<b>No</b> — the status dies on a trade, for both of you"],
   ["Traded to you while on taxi", "<b>Yes</b> — on your taxi or brought up"],
   ["Drafted by you, stashed on taxi, then promoted",
    "<b>Yes</b> — a taxi stint is still holding him, so the chain is unbroken"],
 ]),
 ("note", "This does not dilute rookie picks the way it looks like it might. You only get "
          "<b>%d</b> rookie-keeper slots either way, so the binding constraint is the slots, not "
          "the entry route. What a rookie pick actually buys you is <em>first crack at the "
          "class</em>." % int(kr["rookie"])),
 ("p", "A rookie keeper you trade away becomes a <b>regular keeper</b> for his new owner, priced "
       "at the round he was originally drafted in, with the three-year clock starting over at "
       "year one."),
]),

("franchise", "The franchise slot", "One player per team can survive the three-year wall.", [
 ("list", [
   "Extends him <b>two more years</b> — year %d and year %d." % tuple(_fr_years()),
   "The price is <b>frozen at the highest you have ever paid for him</b>. If he keeps getting "
   "better you are not paying market.",
   "Year %d he is gone. No exceptions." % int(fr["final_year"]),
   "It still uses one of your %d keeper slots. You are buying years, not roster space." % total,
   "Locked in when you submit keepers. It cannot be moved later.",
 ]),
 ("note", "<b>&ldquo;Highest you have ever paid&rdquo; means the earliest round.</b> Which makes "
          "the tag counterintuitive: it is worth the most on a player whose market ran away from "
          "a cheap peak price, and worth <em>nothing</em> on a player who was always a "
          "first-rounder."),
 ("worked", "The right franchise pick", [
   ("Peak price paid", "R5", "his year-three price, back when the market had him at R5"),
   ("Market now", "R1", "he broke out after that"),
   ("Franchise price", "R5", "frozen"),
   ("Banked", "+4 rounds a year", "for two more years"),
 ]),
 ("worked", "The wrong one", [
   ("Peak price paid", "R1", "he has been a first-rounder the whole time"),
   ("Market now", "R1", "still is"),
   ("Franchise price", "R1", "frozen at nothing useful"),
   ("Banked", "+0", "you bought two years at full retail"),
 ]),
 ("p", "One slot. If two of your players hit year four in the same offseason, you pick one and "
       "the other goes back into the veteran draft pool — where anybody, including you, can "
       "draft him again at market price with a fresh clock."),
]),

("taxi", "The taxi squad", "%d slots. A place to park rookies you believe in but cannot use yet."
                           % int(tr["slots"]), [
 ("list", [
   "<b>Any rookie you drafted this year</b> — off the rookie draft or the veteran draft, it "
   "makes no difference. What qualifies him is that he is a rookie and you drafted him, not "
   "which board he came off. A rookie you picked up on waivers does not qualify.",
   "<b>Squads are declared before the first game of week one.</b> A slot still empty at kickoff "
   "stays empty for the season — it is not returned and it cannot be filled later. The point of "
   "the slot is that you commit to a player before you know anything.",
   "<b>The lock runs both ways.</b> Whoever is on taxi at kickoff is your taxi squad for the "
   "season. You cannot swap one rookie for another, and you cannot shuttle a player in and out "
   "week to week to cover a bye. The only exit is promotion, and promotion is permanent.",
   "<b>You cannot start them. Ever.</b> Not for a bye, not for an injury.",
   "They do not count against your bench and they carry over free — no keeper slot used.",
   "You can hold a player up to <b>%d years</b>, but you only have %d slots. One player for two "
   "years or two players for one year each — not four players." % (int(tr["years"]), int(tr["slots"])),
   "<b>Promoting is permanent.</b> Once he is on the active roster he cannot go back.",
   "<b>Promoting does not cost him the rookie-keeper designation.</b> Bring him up in year one "
   "or year two and he is still a rookie keeper: last-round price, no three-year clock. He just "
   "stops being free and starts costing one of your %d rookie keeper slots." % int(kr["rookie"]),
   "No adding to taxi mid-season.",
   "You can trade taxi players. A player who is on taxi when he is traded <b>keeps his rookie "
   "status</b>. He stays on taxi for the new team <em>if</em> that team has a slot free, and his "
   "two years carry over; otherwise he counts as promoted and can take one of its rookie keeper "
   "slots. Decided 27 December 2026.",
 ]),
 ("note", "<b>The squeeze.</b> Hold last year's stash a second season and this year's rookie "
          "picks have nowhere to land. Two slots, two-year clocks and %d rookie picks a year do "
          "not fit together comfortably, and that tension is the whole point of the thing." % rook),
 ("p", "Because taxi costs no keeper slot and a promoted player keeps his rookie designation, a "
       "taxi stint is a <b>free two-year option</b> on a rookie keeper. You are not risking the "
       "asset by stashing him — you are deferring the slot. The scarce thing is the slot, not the "
       "player."),
 ("worked", "What a full farm system looks like", [
   ("On taxi", "2", "costing you nothing at all — no keeper slot, no bench spot"),
   ("Rookie keepers", "%d" % int(kr["rookie"]), "at R%d and R%d, no clock, held for their careers"
    % (last, last - 1)),
   ("Total", "4", "cheap young players carried at once, against %d regular keeper slots still free"
    % int(kr["regular"])),
 ]),
]),

("money", "The money", "$%d a team, and the pot on top of it." % int(config.buy_in() or 0), [
 ("table", ["", ""], [
   ["Buy-in", "$%d for 2026" % int(config.buy_in() or 0)],
   ["Pool", "$%d across %d teams" % (
     int((config.buy_in() or 0) * int(lg["teams"])), int(lg["teams"]))],
   ["Champion", "$%d  (%d%%)" % (_prize("first"), _split()["first"])],
   ["Runner-up", "$%d  (%d%%)" % (_prize("second"), _split()["second"])],
   ["Third", "$%d  (%d%%)" % (_prize("third"), _split()["third"])],
 ]),
 ("note", "<b>The buy-in stays flat</b> (voted 2026-08-30, 4&ndash;3 over $10 more each year). "
          "Because the pot cap is derived from the third-place prize, raising the buy-in "
          "raises the consolation ceiling with it automatically."),
 ("p", "<b>The pot cap is the third-place prize, not a fixed number.</b> It was a flat $200 "
       "until August 2026, and that turned out to be a mistake: against an $800 pool a bubble "
       "team in week 14 was close to indifferent between sneaking into the bracket and missing "
       "on purpose to play for the pot. A 4-seed's shot at the title and the best Chase team's "
       "shot at $200 both came out around $70 of expected value. Pinned to third place the "
       "consolation cannot outrank a playoff finish at any buy-in, and it re-derives itself if "
       "the buy-in ever moves."),
 ("table", ["Above the cap, split", ""], [
   ["Champion", "%d%%" % _ov()["first"]],
   ["Runner-up", "%d%%" % _ov()["second"]],
   ["Third", "%d%%" % _ov()["third"]],
   ["Chase winner", "%d%%" % _ov()["chase"]],
 ]),
 ("note", "That split lands somewhere neat. The Chase winner takes the cap plus %d%% of "
          "overflow; third place takes the third-place prize plus %d%% of overflow. Once the pot "
          "clears the cap those are <b>exactly the same number</b>, and below it the Chase winner "
          "simply takes the whole smaller pot. So the consolation <em>ties</em> a playoff finish "
          "at best and can never beat one. Odd dollars go to the champion, so nobody is counting "
          "out change." % (_ov()["chase"], _ov()["third"])),
]),

("faab", "FAAB and the pot", "$%d for the season, and every dollar you spend is a real dollar."
 % int(ab["budget"]), [
 ("p", "The Chase bracket — the four teams that miss the playoffs, playing weeks %s — does two "
       "things. It weights next year's lottery, and it plays for a cash pot." % (
        ", ".join(str(w) for w in lg["chase_weeks"]))),
 ("p", "The pot is funded by <b>FAAB you actually spend</b>. Win a player for $30 and you owe "
       "$30 at the end of the year. Sit on your budget all season and you owe nothing."),
 ("note", "<b>This ran the other way round until 30 August 2026</b>, when unspent budget was the "
          "thing that came due. The inversion is the point. Billing money you did <em>not</em> "
          "spend tells eight managers to burn the budget or lose it, which turns the back half of "
          "the season into a bidding war over players nobody wants. Billing spend puts a real "
          "price on a claim \u2014 a $30 bid has to be worth thirty actual dollars, not merely "
          "worth more than the next bid."),
 ("note", "<b>A quiet season is a cheap season.</b> If nobody bids, the pot is empty and the "
          "Chase winner takes nothing. That is intended: the prize is funded by exactly the "
          "aggression it exists to price."),
 ("note", "<b>FAAB is tradeable, and the pot doesn&rsquo;t see the trade.</b> A transfer is not a "
          "purchase &mdash; no dollar reaches the pot until somebody actually bids it. What the trade "
          "moves is how much each of you is <em>allowed</em> to bid: buy $50 of a rival&rsquo;s "
          "budget and you may spend $150 and will owe the pot every dollar of it; sell $50 and you may "
          "spend $50. <b>The FAAB itself is cash between the two of you:</b> send $10 with a player and "
          "you owe that manager $10 at season&rsquo;s end. The Pot page keeps the ledger."),
 ("table", ["Where it goes", ""], [
   ["First $%d — the third-place prize" % _cap(), "to whoever wins the Chase bracket"],
   ["Everything above that", "is split: %d%% champion, %d%% runner-up, %d%% third, "
                            "%d%% Chase winner" % (
     _ov()["first"], _ov()["second"], _ov()["third"], _ov()["chase"])],
 ]),
 ("note", "<b>The cap is a ceiling, not a discount.</b> Every dollar you bid comes due either "
          "way. The cap only decides <em>who</em> gets paid, which is what keeps the consolation "
          "prize from ever rivalling the title."),
 ("note", "<b>The cap is the third-place prize, not a fixed number</b> (voted 2026-08-06). At a "
          "flat $200 against an $800 pool a bubble team in week 14 was close to indifferent "
          "between sneaking into the bracket and missing on purpose to play for the pot — the "
          "expected value of each came out around $70. Pinned to third place the consolation can "
          "never outrank a playoff finish, and it re-derives itself if the buy-in changes."),
 ("p", "The point of all of it: a waiver claim is a purchase, not a free roll. If he is worth "
       "$30 to your season, bid $30 and pay it."),
 ("p", "One more waiver rule, and it is about price rather than permission. <b>Anyone can claim "
       "anyone.</b> There is no lock-out on picking a player back up after you cut him — but "
       "dropping him does not wipe what he costs to keep."),
 ("p", "Anyone can claim him \u2014 a league mate, or the manager who just cut him. There is no "
       "waiting period and nobody is blocked."),
 ("table", ["How he reached the wire", "What he costs whoever claims him"], [
   ["Drafted in this league at some point, then dropped",
    "he keeps <b>his draft round as the anchor and his clock where it left off</b>, and the "
    "normal ladder runs from there \u2014 so in year one that is still the round he was drafted "
    "in, whatever the market has done to him since"],
   ["Taken in the 2026 rookie draft, then dropped",
    "<b>R%d</b>, flat in year one, in a regular slot. His rookie-draft round is off a different "
    "board and is never his price" % _prem()],
   ["Never drafted here at all \u2014 undrafted in the veteran draft, then picked up",
    "<b>your last available round.</b> The only genuinely cheap route onto a roster."],
 ]),
 ("note", "<b>Cutting a player gains you nothing, which is why no lock-out is needed.</b> "
          "He carries his draft round onto whoever claims him, so dropping a fading 2nd-rounder "
          "and re-claiming him lands on exactly the number you would have paid by keeping him. "
          "The exploit the old lock-out guarded against stops existing the moment the price "
          "follows the player."),
 ("note", "<b>You cannot launder a price by cutting him.</b> That was the whole point of the old "
          "twelve-month lock-out, and carrying the price does the same job without asking anyone "
          "to police a transaction log — which nobody was going to do, and which Sleeper will "
          "not do for us. It also matches how a keeper already behaves in a trade: the price is a "
          "property of the player's run in this league, not of who happens to hold him."),
 ("p", "Worth knowing before you drop someone in a bye week. A 2nd-rounder you cut for a streamer "
       "is a 2nd-round keeper for whoever grabs him, and he is off your slip either way."),
]),

("lotteries", "The lottery", "One drum from %d. One board means one order." % _one(), [
 ("p", "The drum runs on <b>final standing</b>, worst first. The four playoff teams hold balls by "
       "where they finish; the four teams that miss hold balls by where they finish the "
       "<b>Chase</b>. The champion always holds the fewest, whatever his record."),
 ("note", "<b>7th and 8th go by the regular season.</b> The two teams that lose in the first round "
          "of the Chase are playing for nothing, and the loser of a game between them would get "
          "more balls, so both would want to lose it. That game does not count: the better "
          "regular-season record is 7th and the worse is 8th, with points for breaking a tie. "
          "Decided 27 December 2026."),
 ("table", ["Finish", "Balls"], _ball_rows()),
 ("p", "That is the trade the Chase offers. Win it and you take the pot &mdash; up to $%d &mdash; "
       "and drop to the fewest balls of the four; finish last and you hold the most. Weeks %s stop "
       "being a lap of honour, and nobody has a reason to lose them on purpose: the balls you give "
       "up winning are worth less than the money." % (
        _cap(), ", ".join(str(w) for w in lg["chase_weeks"]))),
 ("note", "The bottom three sit three balls apart rather than eight. The worst team still has "
          "the best odds &mdash; strictly &mdash; but an extra loss is worth about three "
          "percentage points, which is not enough to be worth engineering. Missing the playoffs "
          "should pay; being <em>worse</em> than that should not."),
 ("p", "<b>The drum sets a selection order, not a draft slot.</b> Whoever wins first choice takes "
       "any spot on the board, second choice takes any that is left, and so on. %d selections are "
       "drawn; everyone after that falls in ball order." % int(config.lottery_rules().get("lottery_slots", 2))),
 ("worked", "The guardrails", [
   ("No back-to-back", "1st", "Win first choice and you cannot win first choice the next year. "
                              "You can still win second. Acquiring a pick by trade does not burn "
                              "your eligibility; only winning it does."),
   ("Champion at the floor", "2nd", "Whoever wins the title holds the fewest balls."),
   ("%d does not count" % config.league()["first_season"], "3rd",
    "Season one's orders were drawn flat at random, so winning first choice that year was luck "
    "rather than a weighting. It locks nobody out of %d." % _one()),
 ]),
 ("note", "<b>2026 ran two drums</b> &mdash; a rookie drum on record and a veteran drum on final "
          "standing, with a no-sweep rule between them &mdash; because it had two drafts. Both "
          "retired with the rookie draft. The one drum is the old veteran drum, with 7th and 8th now set by the regular season."),
]),

("calendar", "The offseason, in order", "What happens when.", [
 ("worked", "Order of operations", [
   ("Weeks %s" % "-".join(str(w) for w in (lg["chase_weeks"][0], lg["chase_weeks"][-1])),
    "Chase bracket", "The four non-playoff teams play for the pot and for lottery position."),
   ("Right after", "FAAB settles",
    "Every dollar you bid is totted up and billed. Chase winner takes the first $%d; anything "
    "above that is split between the top three and him." % _cap()),
   ("Then", "Keeper slips",
    "Everyone submits %d: %d regular, %d rookie, franchise tag included if you are using it. "
    "The franchise choice is final at submission." % (
        total, int(kr["regular"]), int(kr["rookie"]))),
   ("Then", "The drum",
    "The lottery runs after slips lock, so everyone knows what picks are actually live before "
    "the balls come out."),
   ("Last", "The draft", "%d rounds, one board, rookies and veterans together, minus every "
                         "pick a keeper ate." % int(config.drafts().get("consolidated_rounds") or 16)),
 ]),
]),

("open", "Still being argued about", "What the rulebook does not settle yet.", [
 ("list", [
   "<b>Year two of the R%d ladder.</b> The written spec gives it as <code>min(5 - 3, adp)</code>, "
   "but taken literally over round numbers that picks the <em>earlier</em>, more expensive round "
   "— which would make a rookie-draft bust cost R%d against an R12 market. It is built as "
   "cheaper-of, the later round, consistent with every other year. Worth confirming." % (
     _prem(), max(1, _prem() - 3)),
   "<b>Nothing has been exercised against real data.</b> Every rule above is unit-tested, but "
   "2026 is the first season and the first keeper slip is a year away. Expect at least one thing "
   "here to read differently once it has actually happened to somebody.",
 ]),
]),
    ]


def _cap() -> int:
    return pot.cap_amount()[0]


def _one() -> int:
    """The first one-drum year."""
    return int(config.lottery_rules().get("single_drum_from") or config.consolidated_from())


def _ball_rows():
    """Finish -> balls, worst first, straight off the configured weights."""
    w = config.lottery_weights()
    cut = int(config.league()["playoff_teams"])
    n = len(w)
    names = []
    for i in range(n):
        place = n - i                      # weights[0] belongs to last place
        if place > cut:
            chase_place = place - cut      # 1 = won the Chase
            names.append(["Chase: " + {1: "won it", 2: "runner-up", 3: "lost in round 1, better regular season"}.get(
                chase_place, "lost in round 1, worse regular season"), "<b>%d</b>" % w[i]])
        else:
            names.append([{1: "Champion", 2: "Runner-up", 3: "Third", 4: "Fourth"}.get(place, "%d" % place),
                          "<b>%d</b>" % w[i]])
    return names


def _split():
    return {k: int(v) for k, v in config.payout_split().items()}


def _ov():
    return {k: int(v) for k, v in config.overflow_split().items()}


def _prize(place: str) -> int:
    return int(round(pot.prize(place) or 0))


def _fr_years():
    start = int(config.keeper_rules()["max_years"]) + 1
    extra = int(config.franchise_rules()["extra_years"])
    return (start, start + extra - 1)
