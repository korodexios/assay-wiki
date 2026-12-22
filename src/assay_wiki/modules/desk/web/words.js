// Every sentence of the page, in English and Slovak. A test compares the two key by key.
export const WORDS = {
  en: {
    "nav.overview": "Overview", "nav.notes": "Notes", "nav.review": "Review", "nav.console": "Console", "nav.out": "Sign out", "nav.as": "Signed in as {who}",
    "search.label": "Search the wiki", "search.hint": "Search everything the wiki knows", "search.none": "Nothing found for “{q}”. Try fewer or other words.",
    "search.agents": "Agent notes", "search.wiki": "Wiki and documentation", "search.results": "Results for “{q}”", "search.clear": "Clear search",
    "overview.calm": "Nothing waits for you", "overview.calm.more": "Agents keep writing notes on their own. When one of them wants something in the wiki, it shows up here.",
    "overview.waiting.1": "1 proposal waits for your decision", "overview.waiting.2": "{n} proposals wait for your decision", "overview.waiting.5": "{n} proposals wait for your decision",
    "overview.waiting.more": "Read it, then approve or reject it.", "overview.open": "Go to Review",
    "overview.recent": "Recently written", "overview.all": "All notes", "overview.agents": "Who writes", "overview.docs": "Documentation kept here", "overview.problems": "Worth a look",
    "overview.unfiled.1": "1 agent note is not in Review yet", "overview.unfiled.2": "{n} agent notes are not in Review yet", "overview.unfiled.5": "{n} agent notes are not in Review yet", "overview.file": "Move to Review",
    "notes.1": "{n} note", "notes.2": "{n} notes", "notes.5": "{n} notes",
    "notes.all": "All agents", "notes.agents": "Agent notes", "notes.wiki": "Approved in the wiki", "notes.docs": "Documentation", "notes.filter": "Filter this list", "notes.nofilter": "No note here matches the filter.",
    "notes.top": "General", "notes.empty": "No notes here yet.", "notes.pick": "Pick a note to read", "notes.pick.more": "The list is on the left. Type in the field at the top to search inside every note.",
    "notes.contents": "On this page", "notes.links": "Linked from", "notes.cut": "This note is longer than the page shows at once. The rest is in the file itself.",
    "notes.source": "File", "notes.copy": "Copy the path", "notes.copied": "Path copied", "notes.gone": "This note is no longer here. It may have been replaced by a newer one.",
    "notes.more": "Showing the first {n} of {all}. Use search to find the others.",
    "tier.bronze": "Unchecked", "tier.silver": "Checked", "tier.gold": "Vouched for", "tier.note": "Written by an agent, not checked by a person",
    "review.waiting": "Waiting", "review.done": "Answered", "review.empty": "Nothing to decide", "review.empty.more": "Proposals from agents will appear here.", "review.nodone": "Nothing was answered yet.",
    "review.pick": "Pick a proposal to read",
    "review.what.1": "If you approve, this note is written into the wiki.", "review.what.2": "If you approve, all {n} notes are written into the wiki together.", "review.what.5": "If you approve, all {n} notes are written into the wiki together.",
    "review.robot": "Filed word for word by a robot. No one has checked the text.",
    "review.old.1": "1 of these notes is out of date.", "review.old.2": "{n} of these notes are out of date.", "review.old.5": "{n} of these notes are out of date.",
    "review.old.more": "Rejecting is usually right: approving would write the old text too.",
    "fresh.current": "The author's current version", "fresh.replaced": "Replaced by a newer note", "fresh.withdrawn": "Withdrawn by its author", "fresh.see": "Read the newer one",
    "review.approve": "Approve", "review.reject": "Reject", "review.later": "Later",
    "review.sure": "Write it into the wiki?", "review.yes": "Yes, write it", "review.no": "Go back",
    "review.why": "Why not? The agent learns from it.", "review.why.old": "Out of date. Propose the current version again.", "review.send": "Reject it",
    "review.approved": "Approved and written into the wiki.", "review.rejected": "Rejected. Nothing was written; the agents keep their notes.", "review.deferred": "Put off. It stays in the list.",
    "review.failed": "It did not go through, nothing changed.", "review.moved": "This proposal changed in the meantime. Here is how it looks now.",
    "review.stale": "Assay Wiki was updated since this was proposed. Renew it, then decide.", "review.renew": "Renew",
    "review.role": "You can read this, but only an operator or an admin can decide.",
    "done.approve": "Approved", "done.reject": "Rejected", "done.defer": "Put off", "done.modify": "Approved with changes", "done.other": "Closed", "done.by": "by {who}", "done.reason": "Reason",
    "state.decided": "Approved, not written yet",
    "kind.proposal_apply": "New notes for the wiki", "kind.proposal_hold": "A proposal the checks held back", "kind.drift": "A source changed after it was captured", "kind.collision": "Two notes want the same place", "kind.contradiction": "Two notes disagree", "kind.overlap": "Two notes cover the same thing", "kind.injection": "A text that tries to give orders", "kind.trust_change": "A change of trust", "kind.retirement": "A note to retire", "kind.other": "A question for a person",
    "act.also": "and {n} more", "act.back": "Back to the list",
    "sign.title": "Sign in to the wiki", "sign.name": "Name", "sign.password": "Password", "sign.keep": "Keep me signed in", "sign.in": "Sign in", "sign.bad": "The name or the password is not right.", "sign.setup": "No account exists yet. Create the first one in the console.", "sign.console": "Other ways to sign in",
    "error.offline": "The wiki does not answer. Check that the service runs, then try again.", "error.retry": "Try again", "error.role": "Your account may not do this.", "error.other": "Something went wrong: {why}",
    "time.now": "just now", "loading": "Loading",
    "problem.how": "How to fix it (for a terminal)",
    "problem.documentation-changed-upstream-and-is-not-yet-vouched-for": "The documentation has a newer version nobody has checked",
    "problem.a-link-points-at-a-note-that-does-not-exist": "A link leads to a note that does not exist",
    "problem.a-note-is-not-readable-utf-8-text": "A note cannot be read as text",
    "problem.a-note-has-no-body": "A note is empty",
    "problem.there-are-more-notes-than-search-covers": "Search does not reach every note",
    "problem.a-captured-source-was-edited-after-it-was-recorded": "A stored source was edited afterwards",
    "problem.a-source-record-is-damaged": "A source record is damaged",
    "problem.a-documentation-corpus-record-is-damaged": "A documentation record is damaged",
    "problem.a-note-is-too-large-for-obsidian-and-small-models": "A note is too long for small models",
  },
  sk: {
    "nav.overview": "Prehľad", "nav.notes": "Poznámky", "nav.review": "Posúdenie", "nav.console": "Konzola", "nav.out": "Odhlásiť", "nav.as": "Prihlásený účet: {who}",
    "search.label": "Hľadať vo wiki", "search.hint": "Hľadať vo všetkom, čo wiki vie", "search.none": "Pre „{q}“ sa nič nenašlo. Skúste menej slov alebo iné.",
    "search.agents": "Poznámky agentov", "search.wiki": "Wiki a dokumentácia", "search.results": "Výsledky pre „{q}“", "search.clear": "Zrušiť hľadanie",
    "overview.calm": "Nič na vás nečaká", "overview.calm.more": "Agenti si poznámky píšu sami. Keď bude niektorý chcieť niečo zapísať do wiki, objaví sa to tu.",
    "overview.waiting.1": "1 návrh čaká na vaše rozhodnutie", "overview.waiting.2": "{n} návrhy čakajú na vaše rozhodnutie", "overview.waiting.5": "{n} návrhov čaká na vaše rozhodnutie",
    "overview.waiting.more": "Prečítajte si ho a potom schváľte alebo zamietnite.", "overview.open": "Prejsť na Posúdenie",
    "overview.recent": "Naposledy napísané", "overview.all": "Všetky poznámky", "overview.agents": "Kto píše", "overview.docs": "Uložená dokumentácia", "overview.problems": "Stojí za pozretie",
    "overview.unfiled.1": "1 poznámka agenta ešte nie je v Posúdení", "overview.unfiled.2": "{n} poznámky agentov ešte nie sú v Posúdení", "overview.unfiled.5": "{n} poznámok agentov ešte nie je v Posúdení", "overview.file": "Presunúť do Posúdenia",
    "notes.1": "{n} poznámka", "notes.2": "{n} poznámky", "notes.5": "{n} poznámok",
    "notes.all": "Všetci agenti", "notes.agents": "Poznámky agentov", "notes.wiki": "Schválené vo wiki", "notes.docs": "Dokumentácia", "notes.filter": "Filtrovať zoznam", "notes.nofilter": "Filtru tu nič nezodpovedá.",
    "notes.top": "Všeobecné", "notes.empty": "Zatiaľ tu nie sú žiadne poznámky.", "notes.pick": "Vyberte poznámku na čítanie", "notes.pick.more": "Zoznam je vľavo. Pole hore hľadá v texte všetkých poznámok.",
    "notes.contents": "Na tejto strane", "notes.links": "Odkazujú sem", "notes.cut": "Poznámka je dlhšia, než sa tu naraz zobrazí. Zvyšok je v samotnom súbore.",
    "notes.source": "Súbor", "notes.copy": "Kopírovať cestu", "notes.copied": "Cesta skopírovaná", "notes.gone": "Táto poznámka tu už nie je. Možno ju nahradila novšia.",
    "notes.more": "Zobrazených je prvých {n} z {all}. Ostatné nájdete hľadaním.",
    "tier.bronze": "Neoverené", "tier.silver": "Skontrolované", "tier.gold": "Potvrdené človekom", "tier.note": "Napísal agent, človek to nekontroloval",
    "review.waiting": "Čaká", "review.done": "Vybavené", "review.empty": "Nie je o čom rozhodovať", "review.empty.more": "Návrhy od agentov sa objavia tu.", "review.nodone": "Zatiaľ nebolo nič vybavené.",
    "review.pick": "Vyberte návrh na čítanie",
    "review.what.1": "Po schválení sa táto poznámka zapíše do wiki.", "review.what.2": "Po schválení sa do wiki zapíšu naraz všetky {n} poznámky.", "review.what.5": "Po schválení sa do wiki zapíše naraz všetkých {n} poznámok.",
    "review.robot": "Slovo za slovom ju podal robot. Text nikto nekontroloval.",
    "review.old.1": "1 z týchto poznámok je zastaraná.", "review.old.2": "{n} z týchto poznámok sú zastarané.", "review.old.5": "{n} z týchto poznámok je zastaraných.",
    "review.old.more": "Zvyčajne je správne zamietnuť: schválením by sa zapísal aj starý text.",
    "fresh.current": "Autorova aktuálna verzia", "fresh.replaced": "Nahradila ju novšia", "fresh.withdrawn": "Autor ju stiahol", "fresh.see": "Prečítať novšiu",
    "review.approve": "Schváliť", "review.reject": "Zamietnuť", "review.later": "Neskôr",
    "review.sure": "Zapísať do wiki?", "review.yes": "Áno, zapísať", "review.no": "Späť",
    "review.why": "Prečo nie? Agent sa z toho učí.", "review.why.old": "Zastarané. Navrhnite znova aktuálnu verziu.", "review.send": "Zamietnuť návrh",
    "review.approved": "Schválené a zapísané do wiki.", "review.rejected": "Zamietnuté. Nič sa nezapísalo, agentom ich poznámky ostávajú.", "review.deferred": "Odložené. Ostáva v zozname.",
    "review.failed": "Nepodarilo sa, nič sa nezmenilo.", "review.moved": "Návrh sa medzitým zmenil. Takto vyzerá teraz.",
    "review.stale": "Assay Wiki sa od podania návrhu aktualizovala. Obnovte ho a potom rozhodnite.", "review.renew": "Obnoviť",
    "review.role": "Môžete čítať, rozhodovať smie len operátor alebo admin.",
    "done.approve": "Schválené", "done.reject": "Zamietnuté", "done.defer": "Odložené", "done.modify": "Schválené so zmenami", "done.other": "Uzavreté", "done.by": "rozhodol účet {who}", "done.reason": "Dôvod",
    "state.decided": "Schválené, ešte nezapísané",
    "kind.proposal_apply": "Nové poznámky do wiki", "kind.proposal_hold": "Návrh, ktorý zastavili kontroly", "kind.drift": "Zdroj sa po uložení zmenil", "kind.collision": "Dve poznámky chcú to isté miesto", "kind.contradiction": "Dve poznámky si odporujú", "kind.overlap": "Dve poznámky sú o tom istom", "kind.injection": "Text, ktorý sa snaží dávať príkazy", "kind.trust_change": "Zmena dôveryhodnosti", "kind.retirement": "Poznámka na vyradenie", "kind.other": "Otázka pre človeka",
    "act.also": "a ešte {n}", "act.back": "Späť na zoznam",
    "sign.title": "Prihlásenie do wiki", "sign.name": "Meno", "sign.password": "Heslo", "sign.keep": "Zapamätať si ma", "sign.in": "Prihlásiť sa", "sign.bad": "Meno alebo heslo nesedí.", "sign.setup": "Zatiaľ neexistuje žiadny účet. Prvý vytvorte v konzole.", "sign.console": "Iné spôsoby prihlásenia",
    "error.offline": "Wiki neodpovedá. Skontrolujte, či služba beží, a skúste znova.", "error.retry": "Skúsiť znova", "error.role": "Váš účet toto nesmie.", "error.other": "Niečo sa pokazilo: {why}",
    "time.now": "práve teraz", "loading": "Načítavam",
    "problem.how": "Ako to opraviť (pre terminál)",
    "problem.documentation-changed-upstream-and-is-not-yet-vouched-for": "Dokumentácia má novšiu verziu, ktorú nikto neskontroloval",
    "problem.a-link-points-at-a-note-that-does-not-exist": "Odkaz vedie na poznámku, ktorá neexistuje",
    "problem.a-note-is-not-readable-utf-8-text": "Poznámka sa nedá prečítať ako text",
    "problem.a-note-has-no-body": "Poznámka je prázdna",
    "problem.there-are-more-notes-than-search-covers": "Hľadanie nedočiahne na všetky poznámky",
    "problem.a-captured-source-was-edited-after-it-was-recorded": "Uložený zdroj niekto neskôr zmenil",
    "problem.a-source-record-is-damaged": "Záznam o zdroji je poškodený",
    "problem.a-documentation-corpus-record-is-damaged": "Záznam o dokumentácii je poškodený",
    "problem.a-note-is-too-large-for-obsidian-and-small-models": "Poznámka je príliš dlhá pre malé modely",
  },
};

let locale = "en";
export function speak(code) { locale = WORDS[code] ? code : "en"; document.documentElement.lang = locale; }
export function language() { return locale; }

export function t(key, values = {}) {
  const text = WORDS[locale][key] ?? WORDS.en[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (whole, name) => values[name] ?? whole);
}
// one, a few, many: Slovak needs three forms, English repeats the second
export function count(key, n) { return t(`${key}.${n === 1 ? 1 : n >= 2 && n <= 4 ? 2 : 5}`, { n }); }
export function known(key, other) { return WORDS.en[key] ? t(key) : t(other); }

export function when(value) {
  const at = typeof value === "number" ? value * 1000 : Date.parse(value);
  if (!at) return "";
  const minutes = Math.round((at - Date.now()) / 60000);
  const say = new Intl.RelativeTimeFormat(locale, { numeric: "auto" });
  if (minutes > -1) return t("time.now");
  if (minutes > -60) return say.format(minutes, "minute");
  if (minutes > -1440) return say.format(Math.round(minutes / 60), "hour");
  if (minutes > -10080) return say.format(Math.round(minutes / 1440), "day");
  return new Date(at).toLocaleDateString(locale, { day: "numeric", month: "long", year: "numeric" });
}
export function exact(value) { return new Date(typeof value === "number" ? value * 1000 : value).toLocaleString(locale); }
