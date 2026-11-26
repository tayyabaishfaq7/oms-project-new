"""Deterministic generators for the seed KNOWLEDGE BASE: original synthetic summaries, contents, reviews, bios,
reading guides and library documents. Nothing here copies real book text, blurbs or reviews."""
import random

from lms.config import settings

LEVEL_ADJ = {0: "core", 1: "introductory", 2: "advanced"}
PREREQ = {0: "some familiarity with the basics of the subject", 1: "no previous knowledge at all",
          2: "a solid grounding in the core material"}
COMPARE = {0: "balanced between ideas and practice", 1: "gentler and slower paced", 2: "denser and more demanding"}

# Paragraph templates per style: (intro variants, middle paragraph, closing variants).
STYLES = {
    "textbook": (
        ["{title} by {author} is {lvl} textbook that guides the reader through {t1}, {t2} and {t3}. It assumes {prereq} and "
         "introduces every idea with a small, concrete example before stating the general rule. The author keeps the focus "
         "on understanding why a method works rather than on memorising steps, which makes the book useful both in class "
         "and for self study.",
         "In {title}, {author} presents {lvl} treatment of {t1} together with {t2} and {t3}. Readers need {prereq}. Each "
         "chapter begins with a motivating problem, develops the theory in plain language and closes with practice "
         "questions of increasing difficulty, so progress can be checked at every stage."],
        "The opening chapters introduce {t1} and then connect it to {t2}. Later sections turn to {t3} and finally {t4}, "
        "with short exercises at the end of every chapter and a worked case study that ties the whole book together. A "
        "reader who finishes the book should be able to explain these topics to a classmate and apply them to a small "
        "project of their own, using the checklists and summary tables provided at the back.",
        ["Compared with the other titles in this collection that deal with {t1}, this book is {cmp}. It supports coursework "
         "in {dept} and also works as a reference when preparing for examinations, and its notes point to further reading "
         "that can be found on the library shelves.",
         "Among the library's books on {t1}, this one is {cmp}. It fits courses in {dept}, offers revision summaries "
         "before every examination season and lists related titles for readers who want to go deeper."]),
    "humanities": (
        ["{title} by {author} is {lvl} study of {t1}, {t2} and {t3}. Rather than offering a single argument, the book sets "
         "out the main viewpoints and invites the reader to weigh the evidence. It assumes {prereq} and explains "
         "specialist terms the first time they appear, so general readers can follow it without difficulty.",
         "{author} wrote {title} as {lvl} guide to {t1} and its neighbouring questions of {t2} and {t3}. The tone is "
         "calm and explanatory, the book assumes {prereq}, and every chapter ends with a short summary of the points "
         "to remember."],
        "The early chapters set the scene and explain {t1}. The middle of the book follows the story through {t2} and "
        "{t3}, summarising the key sources in plain language instead of quoting long passages. The final chapters "
        "consider {t4} and its relevance today, with discussion questions that suit reading groups and tutorials and a "
        "short timeline that helps the reader keep events in order.",
        ["Among the library's books on {t1}, this one stands out for being {cmp}. It will help students of {dept} build a "
         "framework for essays and class discussion and offers a short reading list for further exploration.",
         "Compared with related titles in the collection, this book is {cmp}. It suits students of {dept} who need "
         "background for assignments, and its notes suggest where to read next."]),
    "urdu": (
        ["{title} by {author} is {lvl} work of Urdu literary study focused on {t1}, {t2} and {t3}. The book is written in "
         "clear, readable prose and explains each literary term with an everyday example before moving to the wider "
         "tradition. It assumes {prereq}, so a patient reader can begin without any special preparation.",
         "In {title}, {author} offers {lvl} introduction to {t1}, with attention to {t2} and {t3}. The style is simple "
         "and warm, terms are explained as they appear, and the book assumes {prereq}."],
        "The first chapters trace the background of {t1}. The following chapters examine {t2} and {t3} through "
        "representative examples described in summary rather than long quotation, and the last part discusses {t4} and "
        "how later writers responded. Short exercises invite the reader to read, compare and write about what they have "
        "learned, and a glossary at the end explains the terms used.",
        ["Within the library's Urdu collection, this book is {cmp}. It suits students of {dept} and anyone who enjoys Urdu "
         "literature, and it is a good starting point before moving to more specialised titles.",
         "Among the Urdu titles on the shelves, this book is {cmp}. It is useful for students of {dept} and for general "
         "readers who want to understand the tradition behind the writing they already enjoy."]),
    "selfhelp": (
        ["{title} by {author} is {lvl} practical guide to {t1}, {t2} and {t3}. It speaks directly to students and young "
         "professionals, assumes {prereq}, and keeps theory to a minimum in favour of simple steps that can be tried on the "
         "same day. The advice is realistic about busy schedules and limited money.",
         "{author} wrote {title} as {lvl} companion for anyone who wants to improve {t1}. It also covers {t2} and "
         "{t3}, assumes {prereq}, and gives short, friendly instructions rather than long lectures."],
        "Each chapter begins with a short everyday scenario, explains one idea such as {t1} or {t2}, and ends with an "
        "exercise. Later chapters add {t3} and {t4}, and the final chapter helps the reader combine everything into a "
        "personal plan for the coming month, complete with a weekly review sheet that can be copied and reused as often "
        "as needed.",
        ["Compared with other self-help titles in the collection, this book is {cmp}. It is a good companion for any "
         "student of {dept} who wants to study and work with less stress.",
         "Among the library's personal development books, this one is {cmp}. It is aimed at students from {dept} and "
         "other departments who prefer short, practical advice."]),
    "children": (
        ["{title} by {author} is {lvl} picture-filled book for young readers that explores {t1}, {t2} and {t3}. The "
         "language is simple, the sentences are short, and every page leaves room for the child to look, think and talk "
         "with a parent or teacher. It needs {prereq}, only curiosity and a little time.",
         "{author} created {title} as {lvl} book for children who are beginning to read. It gently introduces {t1}, "
         "{t2} and {t3} with large pictures and short lines, and it needs {prereq}."],
        "The story or activities move gently from {t1} to {t2}, then on to {t3} and {t4}. Each section ends with a small "
        "question or activity so the child can join in, and a short note at the back gives adults ideas for reading aloud "
        "together, asking questions and linking the pages to what the child sees at home and at school every day.",
        ["Among the children's books in the library, this one is {cmp}. It is suitable for early readers and for reading "
         "aloud at home or in the classroom, and it works well for children who enjoy {dept} themes.",
         "Compared with other books in the children's section, this one is {cmp}. Parents and teachers can use it for "
         "story time, and children can return to it again and again."]),
}


# Fourth paragraph per style (how the book is best used); keeps every summary above 150 words.
EXTRA = {
    "textbook": ["The book is organised so that it can be read in order or used chapter by chapter. Worked examples are "
                 "separated from the explanations, formulas are collected in short reference boxes, and review questions "
                 "at the end of each part let the reader test their understanding before moving on."],
    "humanities": ["The book can be read straight through or dipped into by theme. Short boxed biographies introduce the "
                   "main figures, a glossary explains unfamiliar terms, and each part closes with questions that help the "
                   "reader form an opinion supported by evidence."],
    "urdu": ["The book can be read slowly, a chapter at a time, alongside the poems or prose it discusses. Summaries "
             "of key examples, a glossary of literary terms and a list of recommended titles at the end make it easy to "
             "continue the journey independently."],
    "selfhelp": ["The advice is designed to be tried, not just read. Checklists, one-page planners and short reflection "
                 "questions appear throughout, and the author reminds readers to start small, be patient and review "
                 "their progress honestly every week."],
    "children": ["Large type, bright pictures and repeated phrases help young readers build confidence. Adults are "
                 "encouraged to pause on every page, ask what the child notices and let the child retell the story in "
                 "their own words."],
}

AUDIENCE = {
    "textbook": "Students of {dept} who want {lvl} reference on {t1}, and self-learners who prefer worked examples.",
    "humanities": "Students of {dept} and general readers who want a clear, balanced overview of {t1}.",
    "urdu": "Students of Urdu literature and general readers who want to understand {t1} in its tradition.",
    "selfhelp": "Students and young professionals who want practical help with {t1} without long theory.",
    "children": "Young readers, their parents and teachers who enjoy gentle stories and activities about {t1}.",
}

CHAPTERS = {
    "textbook": ["Introduction to {t}", "Core ideas in {t}", "{T} in practice", "Common mistakes in {t}", "Case study on {t}"],
    "humanities": ["Background to {t}", "Key sources on {t}", "Interpreting {t}", "Debates about {t}"],
    "urdu": ["{T} ka pas-e-manzar", "{T} ki numayan misalen", "{T} par tanqeedi nazar"],
    "selfhelp": ["Why {t} matters", "Simple steps for {t}", "Exercise on {t}"],
    "children": ["Let's explore {t}", "Fun with {t}", "Activity time with {t}"],
}

REVIEW_TEMPLATES = [
    "{title} made {t1} much easier to follow for me. The chapters on {t2} were the clearest, and I would have liked a few "
    "more exercises on {t3}. I recommend it to anyone starting out in {dept}. Rating: {stars} out of 5.",
    "I borrowed this before my exams and kept it for the full loan period. The explanation of {t2} saved me hours, and the "
    "summary pages after each chapter are handy. A little dry in places, but reliable. Rating: {stars} out of 5.",
    "A thoughtful book. It does not rush through {t1}, and the examples around {t3} felt fresh. Readers who already know "
    "the basics may skim the first chapter. Rating: {stars} out of 5.",
    "Good value for a library copy: clear language, sensible order, and a useful reading list at the end. The section on "
    "{t4} could be longer. Rating: {stars} out of 5.",
]
REVIEWERS = ["Reader from {dept}", "Final-year student", "Part-time lecturer", "First-year reader", "Book club member"]


def _article(word: str) -> str:
    """Return 'a' or 'an' for the next word (so templates read naturally)."""
    return "an" if word[0] in "aeiou" else "a"


def _fill(template: str, **kw) -> str:
    """Fill a template; '{lvl}' sentences use 'a/an' via a prepared 'lvl_phrase' value."""
    return template.format(**kw)


def book_texts(rng: random.Random, *, title: str, authors: str, topics: list[str], level: int, style: str,
               dept: str, poetry: bool) -> dict:
    """Build every knowledge text for one book: summary document, contents document and the summary word count."""
    t = topics
    adj = LEVEL_ADJ[level]
    # Templates use "is {lvl} textbook": we pass "a core" / "an introductory" so the article is correct.
    lvl = f"{_article(adj)} {adj}"
    kw = dict(title=title, author=authors, t1=t[0], t2=t[1], t3=t[2], t4=t[3], prereq=PREREQ[level],
              cmp=COMPARE[level], dept=dept, lvl=lvl)
    intro_variants, middle, closing_variants = STYLES[style]
    # "{lvl} textbook" -> "a core textbook": the template text already contains 'is'/'as' before {lvl}.
    p1 = rng.choice(intro_variants).format(**kw)
    p2 = middle.format(**kw)
    p3 = rng.choice(closing_variants).format(**kw)
    p4 = rng.choice(EXTRA[style])
    key_topics = "\n".join(f"- {x}" for x in t[:3])
    audience = AUDIENCE[style].format(dept=dept, lvl=lvl, t1=t[0])
    gloss = ""
    if style == "urdu":
        # Roman Urdu glossary line so Roman Urdu questions find Urdu literature books.
        extra = ", khaas taur par Urdu shayari ke talib-e-ilmon ke liye" if poetry else ""
        gloss = f"\n\nRoman Urdu: Yeh kitab {t[0]} aur {t[1]} ke mutalee ke liye hai{extra}."
    summary = (f"## Summary\n{p1}\n\n{p2}\n\n{p4}\n\n{p3}{gloss}\n\n## Key topics\n{key_topics}\n\n"
               f"## Who should read this\n{audience}")
    # Table of contents: opening chapter, 1-2 chapters per topic (4-8), closing chapter => 6 to 10 chapters.
    chapters = ["Welcome and how to use this book"]
    for topic in t:
        for pattern in rng.sample(CHAPTERS[style], rng.choice([1, 2])):
            chapters.append(pattern.format(t=topic, T=topic[0].upper() + topic[1:]))
    chapters.append("Review and further reading")
    toc = "## Table of contents\n" + "\n".join(f"{i}. {c}" for i, c in enumerate(chapters, 1))
    return {"summary": summary, "toc": toc, "intro": p1, "summary_words": len(f"{p1} {p2} {p3} {p4}".split()),
            "chapter_count": len(chapters)}


def review_text(rng: random.Random, *, title: str, topics: list[str], dept: str) -> str:
    """Two short, original reader reviews for one book, as a single document."""
    parts = []
    for tpl in rng.sample(REVIEW_TEMPLATES, 2):
        who = rng.choice(REVIEWERS).format(dept=dept)
        body = tpl.format(title=title, t1=topics[0], t2=topics[1], t3=topics[2], t4=topics[3], dept=dept,
                          stars=rng.choice([3, 4, 4, 5]))
        parts.append(f"### Review by {who}\n{body}")
    return "## Reader reviews\n" + "\n\n".join(parts)


def author_bio(name: str, category: str, topics: list[str]) -> str:
    """A short, invented biography for one author."""
    return (f"## About the author\n{name} writes mainly about {category.lower()}, with a particular interest in "
            f"{topics[0]} and {topics[1]}. A former university lecturer in the region, {name.split()[0]} is known for clear "
            f"explanations, patient examples and a habit of testing every chapter with real students before publication. "
            f"The books are widely used as course companions and as starting points for independent reading.")


# Reading guides: (branch code, title, introduction, [(subject base title, level index), ...]).
GUIDES = [
    ("SCI", "Beginner's path to Machine Learning",
     "This guide suggests an order for readers who want to learn machine learning from the beginning. Start with the "
     "mathematics, learn to program, and only then move to the learning algorithms themselves.",
     [("Linear Algebra", 1), ("Probability and Statistics", 1), ("Python Programming", 1), ("Machine Learning", 1),
      ("Machine Learning", 0), ("Artificial Intelligence", 1)]),
    ("LAW", "Preparing for LLB exams",
     "A revision path for LLB students. Begin with the constitution, then move through the main branches of private "
     "and criminal law, and finish with research and writing skills for essays and moot courts.",
     [("Constitutional Law of Pakistan", 0), ("Criminal Law", 1), ("Law of Contract", 1), ("Law of Torts", 1),
      ("Jurisprudence", 1), ("Legal Research and Writing", 0)]),
    ("SCI", "Learning SQL and databases from scratch",
     "For readers who want to work with data. Learn the language of queries first, then study how database systems are "
     "designed, and finish with advanced material on performance and design.",
     [("SQL", 1), ("Database Systems", 1), ("Database Systems", 0), ("SQL", 2), ("Database Systems", 2)]),
    ("CEN", "A first journey into Urdu poetry",
     "A gentle reading path for anyone new to Urdu poetry (shayari). Start with the ghazal, compare it with the modern "
     "nazm, then explore elegy and praise poetry and the history that connects them.",
     [("Urdu Ghazal ki Riwayat", 1), ("Jadeed Urdu Nazm", 1), ("Marsiya aur Qasida", 0), ("Tareekh-e-Adab-e-Urdu", 1)]),
    ("CEN", "Understanding the history of South Asia",
     "A path through the history of the subcontinent from early kingdoms to independence, written for students who "
     "need background for history courses.",
     [("History of South Asia", 1), ("The Mughal Empire", 0), ("The Colonial Period in India", 0),
      ("The Pakistan Movement", 0)]),
    ("CEN", "Starting your programming journey",
     "For first-year students with no programming experience: learn Python, then add SQL and the ideas behind "
     "databases so you can build small data-driven projects.",
     [("Python Programming", 1), ("Python Programming", 0), ("SQL", 1), ("Database Systems", 1)]),
    ("SCI", "Reading list for first-year medical students",
     "A starter list for first-year medical students covering body structure, function and chemistry, plus a practical "
     "book on emergency care.",
     [("Human Anatomy", 1), ("Human Physiology", 1), ("Biochemistry", 1), ("First Aid and Emergency Care", 0)]),
    ("LAW", "Economics basics for law students",
     "Law students often meet economic ideas in commercial and public law. This path builds the basics, then connects "
     "them to the Pakistani setting and to constitutional questions.",
     [("Microeconomics", 1), ("Macroeconomics", 1), ("Economics of Pakistan", 0), ("Public Economics", 0),
      ("Constitutional Law of Pakistan", 1)]),
]


def guide_text(intro: str, items: list[tuple[str, list[str]]]) -> str:
    """Render a reading guide: introduction plus an ordered list that names real catalogue books."""
    lines = [f"{i}. {title} - useful for {topics[0]} and {topics[1]}." for i, (title, topics) in enumerate(items, 1)]
    return f"## Overview\n{intro}\n\n## Suggested reading order\n" + "\n".join(lines)


def shared_library_docs() -> list[tuple[str, str, str, str]]:
    """Library documents shared by all branches: (doc_type, title, language, content). Numbers come from settings."""
    s = settings
    borrowing = (
        f"## Borrowing policy\nEvery student may keep up to {s.max_active_loans} books at the same time. The standard loan "
        f"period is {s.loan_days} days. A loan can be renewed up to {s.max_renewals} times, each time for {s.renew_days} more "
        f"days, but only when nobody is waiting for the book and the loan is not overdue.\n\n## Who cannot borrow\n"
        f"A student cannot borrow while holding an overdue book, while unpaid fines are above PKR {s.fine_block_limit}, or "
        f"while the membership is suspended.\n\n## Reservations\nWhen all copies of a book are issued, a student can join "
        f"the waiting queue. The queue is first in, first out. When a copy comes back it is held for the first student in "
        f"the queue for {s.reservation_hold_days} days; after that the hold expires and passes to the next student.")
    fines = (
        f"## Fine policy\nA book returned late costs PKR {s.fine_per_day} for every day it is overdue, with no grace period. "
        f"The late fine is never higher than the price of the book.\n\n## Lost books\nA lost book is charged at the price of "
        f"the book plus a handling fee of PKR {s.lost_fee}.\n\n## Damaged books\nThe librarian decides the charge for a "
        f"damaged book and enters the amount.\n\n## Paying and waivers\nFines are paid at the circulation desk. A librarian "
        f"may waive a fine in special cases and must record a note. All amounts are in Pakistani rupees (PKR).")
    membership = (
        "## Membership rules\nMembership is open to enrolled students with a valid roll number. A membership has one of "
        "three states: active, suspended or graduated. Suspended members cannot borrow until the librarian restores the "
        "membership. Graduated members keep their history but cannot borrow. Report a lost library card to the circulation "
        "desk so a replacement can be issued.")
    faq_en = (
        f"## Frequently asked questions\n**How long can I keep a book?** {s.loan_days} days, with up to {s.max_renewals} "
        f"renewals of {s.renew_days} days each.\n\n**How many books can I borrow?** Up to {s.max_active_loans} at the same "
        f"time.\n\n**What happens if I return a book late?** You pay PKR {s.fine_per_day} per overdue day, never more than "
        f"the book price.\n\n**Can I reserve a book that is out?** Yes, ask at the desk or use the reserve option in the "
        f"app. You will be told when it is ready, and it is held for {s.reservation_hold_days} days.\n\n**What if I lose a "
        f"book?** Tell the librarian at once. The charge is the book price plus PKR {s.lost_fee}.")
    faq_roman = (
        f"## Aksar poochhay jaane walay sawalat\n**Kitab kitne din ke liye mil sakti hai?** Har talib-e-ilm kitab "
        f"{s.loan_days} din ke liye le sakta hai aur {s.max_renewals} baar, har baar {s.renew_days} din ki tawseeh karwa "
        f"sakta hai.\n\n**Ek waqt mein kitni kitabein mil sakti hain?** Ek waqt mein {s.max_active_loans} kitabein.\n\n"
        f"**Kitab der se wapas karne par jurmana kitna hai?** Har late din ka jurmana {s.fine_per_day} rupay hai, aur yeh "
        f"kitab ki qeemat se zyada nahi hoga.\n\n**Kitab gum ho jaye to kya karein?** Foran librarian ko batayein. Jurmana "
        f"kitab ki qeemat aur {s.lost_fee} rupay fees hoga.\n\n**Kitab reserve ho sakti hai?** Ji haan, jab sab copies issue "
        f"hon to aap queue mein shamil ho sakte hain.")
    faq_urdu = (
        f"## اکثر پوچھے جانے والے سوالات\n**کتاب کتنے دن کے لیے مل سکتی ہے؟** ہر طالب علم کتاب {s.loan_days} دن کے لیے لے "
        f"سکتا ہے اور {s.max_renewals} بار، ہر بار {s.renew_days} دن کی توسیع کروا سکتا ہے۔\n\n**ایک وقت میں کتنی کتابیں مل "
        f"سکتی ہیں؟** ایک طالب علم بیک وقت {s.max_active_loans} کتابیں لے سکتا ہے۔\n\n**تاخیر سے واپسی پر جرمانہ کتنا ہے؟** ہر "
        f"تاخیر والے دن کا جرمانہ {s.fine_per_day} روپے ہے، اور یہ کتاب کی قیمت سے زیادہ نہیں ہو گا۔\n\n**کتاب گم ہو جائے تو "
        f"کیا کریں؟** فوراً لائبریرین کو بتائیں۔ جرمانہ کتاب کی قیمت اور {s.lost_fee} روپے فیس ہو گا۔")
    return [
        ("library_policy", "Borrowing policy", "en", borrowing),
        ("library_policy", "Fine policy", "en", fines),
        ("library_policy", "Membership rules", "en", membership),
        ("faq", "Library FAQ (English)", "en", faq_en),
        ("faq", "Library FAQ (Roman Urdu)", "ur-Latn", faq_roman),
        ("faq", "Library FAQ (Urdu)", "ur", faq_urdu),
    ]


# Opening hours differ per branch, so they are branch-specific documents.
HOURS = {
    "CEN": "Monday to Friday 8:30 am to 8:00 pm, Saturday 9:00 am to 2:00 pm, closed on Sunday and public holidays.",
    "SCI": "Monday to Friday 8:00 am to 9:00 pm during term, Saturday 9:00 am to 4:00 pm, closed on Sunday.",
    "LAW": "Monday to Friday 9:00 am to 6:00 pm, Saturday 10:00 am to 1:00 pm, closed on Sunday and court holidays.",
}


def opening_hours_text(branch_name: str, code: str) -> str:
    """Opening-hours document for one branch."""
    return f"## Opening hours of the {branch_name}\nThe {branch_name} is open {HOURS[code]}"
