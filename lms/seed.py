"""Deterministic, idempotent seed: `python -m app.seed [--reset] [--force]`.

Creates 3 branches, users, ~330 books / ~750 copies, 90 days of loan history, guaranteed demo cases and the full
synthetic KNOWLEDGE BASE. Refuses a non-local database unless --force is given. All text is original synthetic data.
"""
import argparse
import random
import sys
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

import lms.models  # noqa: F401
from app import db as database
from lms.config import settings
from lms.core.hashing import content_hash
from lms.core.security import hash_password
from lms.core.time import local_today
from lms.migrations import run_migrations
from lms.models import (AuditLog, Author, Book, BookAuthor, BookCopy, Category, Fine, KnowledgeDocument, Library, Loan,
                        Member, Reservation, User)
from lms.seed_data import catalog_data as cd
from lms.seed_data import knowledge_text as kt
from lms.seed_data.people import AUTHOR_FIRST, AUTHOR_LAST, FIRST_F, FIRST_M, LAST
from lms.services.fines import late_fine, lost_fine

SEED = 20260101
SUPERADMIN_PASSWORD = "Admin@Library2026"
LIBRARIAN_PASSWORD = "Librarian@2026!"
STUDENT_PASSWORD = "Student@2026!!"

# Short codes used in shelf marks and roll numbers.
CAT_CODE = {"Computer Science": "CS", "Mathematics": "MA", "Physics": "PH", "Medicine": "MD", "Literature": "LT",
            "Urdu Adab": "UA", "History": "HI", "Islamic Studies": "IS", "Self-Help": "SH", "Children": "CH",
            "Law": "LW", "Economics": "EC"}
DEPT_CODE = {"English": "EN", "Urdu": "UR", "History": "HI", "Islamic Studies": "IS", "Computer Science": "CS",
             "Economics": "EC", "Mathematics": "MT", "Physics": "PY", "Chemistry": "CH", "MBBS": "MB",
             "Software Engineering": "SE", "LLB": "LB", "Political Science": "PS", "International Relations": "IR"}

# Named demo students per branch, in this order: (at the 3-loan limit, blocked by fines, normal, no history).
DEMO_STUDENTS = {
    "CEN": ["Ayesha Khan", "Bilal Ahmed", "Hamza Tariq", "Sana Malik"],
    "SCI": ["Maryam Qureshi", "Talha Mirza", "Danish Iqbal", "Hira Javed"],
    "LAW": ["Zainab Raza", "Omar Siddiqui", "Faisal Awan", "Nimra Butt"],
}
# Per branch: books held by the limit student, books behind the fines, the all-copies-issued book, the 30+ days overdue.
DEMO_BOOKS = {
    "CEN": dict(limit=[("Urdu Afsana", 0), ("Personal Finance", 0), ("Python Programming", 0)],
                fines=[("Python Programming", 1), ("SQL", 0)], allout=("Database Systems", 0),
                overdue=("Urdu Novel ka Irtiqa", 0)),
    "SCI": dict(limit=[("Calculus", 0), ("Optics", 0), ("Biochemistry", 0)],
                fines=[("Machine Learning", 0), ("Computer Networks", 0)], allout=("Database Systems", 0),
                overdue=("Operating Systems", 0)),
    "LAW": dict(limit=[("Family Law", 0), ("Property Law", 0), ("International Law", 0)],
                fines=[("Constitutional Law of Pakistan", 0), ("Microeconomics", 0)], allout=("Law of Contract", 0),
                overdue=("Criminal Law", 0)),
}
# Loan-history scenarios and their weights (percent-like).
SCENARIOS = [("returned_ontime", 44), ("returned_late", 14), ("active", 11), ("due_soon", 6), ("overdue_1", 3),
             ("overdue_30", 3), ("overdue_other", 4), ("lost", 3), ("damaged", 3), ("renewed", 9)]
ACTIVE_KINDS = {"active", "due_soon", "overdue_1", "overdue_30", "overdue_other", "renewed"}


def is_local(url: str) -> bool:
    """True when the database URL points at this machine (SQLite file or localhost)."""
    u = make_url(url)
    return u.get_backend_name() == "sqlite" or (u.host or "localhost") in ("localhost", "127.0.0.1", "::1")


class Seeder:
    """Holds the state shared by the seeding steps (session, random generator, lookups)."""

    def __init__(self, db: Session):
        self.db = db
        self.rng = random.Random(SEED)
        self.today = local_today()
        self.libs: dict[str, Library] = {}
        self.librarians: dict[str, User] = {}
        self.cats: dict[tuple[str, str], Category] = {}
        self.books: dict[str, dict[tuple[str, int], dict]] = {c: {} for c in cd.BRANCHES}
        self.copies: dict[str, list[BookCopy]] = {c: [] for c in cd.BRANCHES}
        self.members: dict[str, list[Member]] = {c: [] for c in cd.BRANCHES}
        self.demo_members: dict[str, list[Member]] = {c: [] for c in cd.BRANCHES}
        self.intervals: dict[int, list[tuple[date, date]]] = {}  # copy_id -> busy (issue, end) periods
        self.active_count: dict[int, int] = {}  # member_id -> active loans
        self.unpaid: dict[int, int] = {}  # member_id -> unpaid fine total
        self.used_emails: set[str] = set()
        self.logins: list[tuple[str, str, str, str]] = []
        self.hashes = {r: hash_password(p) for r, p in
                       (("sa", SUPERADMIN_PASSWORD), ("lib", LIBRARIAN_PASSWORD), ("stu", STUDENT_PASSWORD))}

    # ---------- people and branches ----------
    def create_branches_and_staff(self) -> None:
        """Create the 3 libraries, the superadmin and one librarian per branch."""
        db = self.db
        for code, (name, address, _depts) in cd.BRANCHES.items():
            lib = Library(name=name, code=code, address=address)
            db.add(lib)
            self.libs[code] = lib
        db.flush()
        sa = User(email="superadmin@example.com", password_hash=self.hashes["sa"], full_name="Super Admin",
                  role="superadmin")
        db.add(sa)
        self.logins.append(("superadmin", sa.email, SUPERADMIN_PASSWORD, "all branches"))
        for code, lib in self.libs.items():
            u = User(library_id=lib.id, email=f"librarian.{lib.name.split()[0].lower()}@example.com",
                     password_hash=self.hashes["lib"], full_name=f"{lib.name.split()[0]} Librarian", role="librarian")
            db.add(u)
            self.librarians[code] = u
            self.logins.append(("librarian", u.email, LIBRARIAN_PASSWORD, lib.name))
        db.flush()

    def _student(self, code: str, full_name: str, demo_note: str | None) -> Member:
        """Create one student (User + Member) in a branch with a unique e-mail and roll number."""
        rng = self.rng
        dept = rng.choice(cd.BRANCHES[code][2])
        first, last = full_name.split()[0], full_name.split()[-1]
        email = f"{first}.{last}@example.com".lower()
        n = 1
        while email in self.used_emails:
            n += 1
            email = f"{first}.{last}{n}@example.com".lower()
        self.used_emails.add(email)
        user = User(library_id=self.libs[code].id, email=email, password_hash=self.hashes["stu"], full_name=full_name,
                    role="student")
        self.db.add(user)
        self.db.flush()
        roll = f"{rng.randint(21, 25)}-{DEPT_CODE[dept]}-{len(self.members[code]) + 1:03d}"
        member = Member(library_id=self.libs[code].id, user_id=user.id, roll_no=roll, full_name=full_name,
                        department=dept, semester=rng.randint(1, 8), phone=f"03{rng.randint(0, 4)}{rng.randint(0, 9)}-"
                        f"{rng.randint(1000000, 9999999)}", status="active", max_books=settings.max_active_loans)
        self.db.add(member)
        self.db.flush()
        self.members[code].append(member)
        if demo_note:
            self.logins.append(("student", email, STUDENT_PASSWORD, f"{self.libs[code].name}: {demo_note}"))
        return member

    def create_students(self) -> None:
        """Create demo students first, then fill each branch to 40 students (a few suspended or graduated)."""
        notes = ["at the 3-loan limit", "blocked by unpaid fines above PKR 500", "normal: due soon + small fine",
                 "no history"]
        # Demo students of ALL branches come first so their e-mail addresses stay clean (no numeric suffix).
        for code in cd.BRANCHES:
            for name, note in zip(DEMO_STUDENTS[code], notes):
                self.demo_members[code].append(self._student(code, name, note))
        for code in cd.BRANCHES:
            while len(self.members[code]) < 40:
                pool = FIRST_M if self.rng.random() < 0.5 else FIRST_F
                name = f"{self.rng.choice(pool)} {self.rng.choice(LAST)}"
                if name in DEMO_STUDENTS[code]:
                    continue
                self._student(code, name, None)
            # Two non-demo students per branch show the other member states.
            extra = [m for m in self.members[code] if m not in self.demo_members[code]]
            extra[0].status = "suspended"
            extra[1].status = "graduated"

    # ---------- catalogue ----------
    def create_catalogue(self) -> None:
        """Create categories, authors, books, copies and the book-level knowledge documents."""
        db, rng = self.db, self.rng
        names = [f"{f} {l}" for f in AUTHOR_FIRST for l in AUTHOR_LAST]
        rng.shuffle(names)
        name_iter = iter(names)
        pools: dict[tuple[str, str], list[Author]] = {}
        author_info: dict[int, tuple[str, list[str]]] = {}  # author id -> (category, topics of first book)
        seq = {c: 0 for c in cd.BRANCHES}
        used_isbn: dict[str, set[str]] = {c: set() for c in cd.BRANCHES}
        for cat_name, style, default_branches, patterns, subjects in cd.CATEGORIES:
            for si, (base, topic_str, extra) in enumerate(subjects):
                topics = topic_str.split(";")
                for code in list(default_branches) + list(extra):
                    lib = self.libs[code]
                    if (code, cat_name) not in self.cats:
                        cat = Category(library_id=lib.id, name=cat_name)
                        db.add(cat)
                        db.flush()
                        self.cats[(code, cat_name)] = cat
                        pool = [Author(library_id=lib.id, name=next(name_iter)) for _ in range(5)]
                        db.add_all(pool)
                        db.flush()
                        pools[(code, cat_name)] = pool
                    cat, pool = self.cats[(code, cat_name)], pools[(code, cat_name)]
                    for level in range(3):
                        seq[code] += 1
                        self._create_book(code, lib, cat, cat_name, style, patterns, base, topics, si, level, pool,
                                          seq[code], used_isbn[code], author_info)
        db.flush()
        self._author_bios(author_info)

    def _create_book(self, code, lib, cat, cat_name, style, patterns, base, topics, si, level, pool, n, used_isbn,
                     author_info) -> None:
        """Create one book with its authors, copies, summary, contents and (for about a third) reviews."""
        db, rng = self.db, self.rng
        title = patterns[level].format(b=base)
        isbn = f"978-969-{rng.randint(1000000, 9999999)}"
        while isbn in used_isbn:
            isbn = f"978-969-{rng.randint(1000000, 9999999)}"
        used_isbn.add(isbn)
        lo, hi = cd.PRICE_RANGE[style]
        authors = [pool[(si * 3 + level) % 5]]
        if rng.random() < 0.3:
            authors.append(pool[(si * 3 + level + 2) % 5])
        author_names = " and ".join(a.name for a in authors)
        texts = kt.book_texts(rng, title=title, authors=author_names, topics=topics, level=level, style=style,
                              dept=cat_name, poetry=base in cd.POETRY_SUBJECTS)
        book = Book(library_id=lib.id, title=title, isbn=isbn, publisher=rng.choice(cd.PUBLISHERS),
                    year=rng.randint(1998, 2025), language="ur" if style == "urdu" else "en", category_id=cat.id,
                    price=round(rng.randint(lo, hi) / 50) * 50, description=texts["intro"])
        db.add(book)
        db.flush()
        for a in authors:
            db.add(BookAuthor(book_id=book.id, author_id=a.id, library_id=lib.id))
            author_info.setdefault(a.id, (cat_name, topics))
        n_copies = rng.choice([1, 2, 2, 3, 3, 3])
        if (base, level) == DEMO_BOOKS[code]["allout"]:
            n_copies = 3
        shelf = f"{CAT_CODE[cat_name]}-{rng.randint(1, 14):02d}{rng.choice('ABCD')}"
        for i in range(1, n_copies + 1):
            c = BookCopy(library_id=lib.id, book_id=book.id, barcode=f"{code}-{n:04d}-{i}", shelf=shelf,
                         condition=rng.choice(["good", "good", "good", "fair"]), status="available")
            db.add(c)
            self.copies[code].append(c)
        self.books[code][(base, level)] = {"book": book, "topics": topics, "authors": authors, "cat": cat_name}
        for doc_type, title_suffix, content in (("summary", "Summary", texts["summary"]),
                                                ("table_of_contents", "Table of contents", texts["toc"])):
            self._doc(lib.id, book.id, None, doc_type, f"{title}: {title_suffix}", "en", content)
        if rng.random() < 0.34:  # about a third of the books get two reader reviews
            self._doc(lib.id, book.id, None, "review", f"{title}: Reader reviews", "en",
                      kt.review_text(rng, title=title, topics=topics, dept=cat_name))

    def _doc(self, library_id, book_id, author_id, doc_type, title, language, content) -> None:
        """Add one knowledge document (not yet indexed)."""
        self.db.add(KnowledgeDocument(library_id=library_id, book_id=book_id, author_id=author_id, doc_type=doc_type,
                                      title=title, language=language, content=content,
                                      content_hash=content_hash(content)))

    def _author_bios(self, author_info) -> None:
        """One short biography document per author."""
        for author_id, (cat_name, topics) in author_info.items():
            a = self.db.get(Author, author_id)
            self._doc(a.library_id, None, a.id, "author_bio", f"About {a.name}", "en",
                      kt.author_bio(a.name, cat_name, topics))

    def create_library_documents(self) -> None:
        """Shared policy/FAQ documents, per-branch opening hours and the 8 reading guides."""
        for doc_type, title, lang, content in kt.shared_library_docs():
            self._doc(None, None, None, doc_type, title, lang, content)
        for code, lib in self.libs.items():
            self._doc(lib.id, None, None, "library_policy", f"Opening hours: {lib.name}", "en",
                      kt.opening_hours_text(lib.name, code))
        for code, title, intro, items in kt.GUIDES:
            found = [(self.books[code][key]["book"].title, self.books[code][key]["topics"]) for key in items]
            self._doc(self.libs[code].id, None, None, "reading_guide", title, "en", kt.guide_text(intro, found))

    # ---------- circulation ----------
    def _busy(self, copy_id: int, start: date, end: date) -> bool:
        """True when the copy is already lent during any part of [start, end]."""
        return any(s <= end and start <= e for s, e in self.intervals.get(copy_id, []))

    def _loan(self, code, copy, member, issue, due, ret, status, renew=0) -> Loan:
        """Insert one loan row and remember its busy period."""
        loan = Loan(library_id=self.libs[code].id, copy_id=copy.id, member_id=member.id,
                    issued_by=self.librarians[code].id, issue_date=issue, due_date=due, return_date=ret, status=status,
                    renew_count=renew)
        self.db.add(loan)
        self.db.flush()
        self.intervals.setdefault(copy.id, []).append((issue, ret if status == "returned" else date.max))
        if status == "active":
            self.active_count[member.id] = self.active_count.get(member.id, 0) + 1
            copy.status = "issued"
        elif status == "lost":
            copy.status = "lost"
        return loan

    def _fine(self, code, loan, member, amount, reason, status, on: date, waived_by=None, note=None) -> None:
        """Insert one fine with the right paid/waived metadata."""
        paid_at = datetime.combine(min(on + timedelta(days=1), self.today), time(9)) if status == "paid" else None
        self.db.add(Fine(library_id=self.libs[code].id, loan_id=loan.id, member_id=member.id, amount=amount,
                         reason=reason, status=status, paid_at=paid_at, waived_by=waived_by, note=note,
                         created_at=datetime.combine(on, time(8))))
        if status == "unpaid":
            self.unpaid[member.id] = self.unpaid.get(member.id, 0) + amount

    def _free_copy(self, code, book_key, start: date, end: date) -> BookCopy:
        """First copy of a catalogue book that is not busy during the period (used by demo cases)."""
        for c in self.copies[code]:
            if c.book_id == self.books[code][book_key]["book"].id and not self._busy(c.id, start, end):
                return c
        raise RuntimeError(f"no free copy for demo book {book_key} in {code}")

    def create_demo_cases(self) -> None:
        """Guaranteed demo situations in every branch (see DEMO_STUDENTS / DEMO_BOOKS)."""
        t = self.today
        for code in cd.BRANCHES:
            limit_m, fines_m, normal_m, _none_m = self.demo_members[code]
            spec = DEMO_BOOKS[code]
            # a) student at the 3-loan limit, none overdue
            for key, days_left in zip(spec["limit"], (5, 9, 2)):
                due = t + timedelta(days=days_left)
                self._loan(code, self._free_copy(code, key, due - timedelta(days=14), date.max), limit_m,
                           due - timedelta(days=14), due, None, "active")
            # b) student blocked by two unpaid late fines above PKR 500 (25 and 40 days late on pricey books)
            for key, days_late in zip(spec["fines"], (25, 40)):
                book = self.books[code][key]["book"]
                book.price = max(book.price, 1500)  # keep the cap above the fine so the amounts are not truncated
                due = t - timedelta(days=days_late + 20)
                ret = due + timedelta(days=days_late)
                loan = self._loan(code, self._free_copy(code, key, due - timedelta(days=14), ret), fines_m,
                                  due - timedelta(days=14), due, ret, "returned")
                self._fine(code, loan, fines_m, late_fine(due, ret, book.price), "late", "unpaid", ret)
            # c) normal student: one loan due in 2 days and one earlier late return with a small unpaid fine
            key = spec["limit"][0]  # book of the earlier late return
            due = t + timedelta(days=2)
            self._loan(code, self._free_copy(code, spec["fines"][1], due - timedelta(days=14), date.max), normal_m,
                       due - timedelta(days=14), due, None, "active")
            old_due = t - timedelta(days=30)
            old_ret = old_due + timedelta(days=12)
            book = self.books[code][key]["book"]
            loan = self._loan(code, self._free_copy(code, key, old_due - timedelta(days=14), old_ret), normal_m,
                              old_due - timedelta(days=14), old_due, old_ret, "returned")
            self._fine(code, loan, normal_m, late_fine(old_due, old_ret, book.price), "late", "unpaid", old_ret)
            # d) a book overdue by more than 30 days (held by a random ordinary student)
            borrower = self._ordinary_member(code)
            due = t - timedelta(days=34)
            self._loan(code, self._free_copy(code, spec["overdue"], due - timedelta(days=14), date.max), borrower,
                       due - timedelta(days=14), due, None, "active")
            # e) a book whose copies are ALL issued, with 2 students waiting in the queue
            copies = [c for c in self.copies[code] if c.book_id == self.books[code][spec["allout"]]["book"].id]
            for i, copy in enumerate(copies):
                due = t + timedelta(days=3 + 3 * i)
                self._loan(code, copy, self._ordinary_member(code), due - timedelta(days=14), due, None, "active")
            book = self.books[code][spec["allout"]]["book"]
            for days_ago in (3, 1):
                m = self._ordinary_member(code)
                self.db.add(Reservation(library_id=self.libs[code].id, book_id=book.id, member_id=m.id,
                                        status="waiting", created_at=datetime.combine(t - timedelta(days=days_ago),
                                                                                      time(10))))
            self.db.flush()

    def _ordinary_member(self, code: str, cap: int | None = 2) -> Member:
        """A random active, non-demo student; with a cap, only students with fewer active loans than the cap."""
        pool = [m for m in self.members[code] if m not in self.demo_members[code] and m.status == "active"
                and (cap is None or self.active_count.get(m.id, 0) < cap)]
        return self.rng.choice(pool)

    def create_history(self) -> None:
        """90 days of random loan history per branch following the weighted scenarios."""
        rng, t = self.rng, self.today
        kinds = [k for k, _w in SCENARIOS]
        weights = [w for _k, w in SCENARIOS]
        for code in cd.BRANCHES:
            for _ in range(round(len(self.copies[code]) * 0.6)):
                kind = rng.choices(kinds, weights)[0]
                issue, due, ret, status, renew = self._dates(kind)
                # Damaged copies leave circulation, so nothing may be lent after the damage (open-ended check).
                end = ret if status == "returned" and kind != "damaged" else date.max
                copy = self._pick_copy(code, issue, end)
                member = self._pick_member(code, kind)
                if copy is None or member is None:
                    continue
                loan = self._loan(code, copy, member, issue, due, ret, status, renew)
                self._finish(code, kind, loan, copy, member, due, ret)
            self.db.flush()

    def _dates(self, kind: str):
        """(issue, due, return, status, renew_count) for a scenario, relative to today."""
        rng, t, d14 = self.rng, self.today, timedelta(days=14)
        if kind == "returned_ontime":
            issue = t - timedelta(days=rng.randint(15, 90))
            return issue, issue + d14, issue + timedelta(days=rng.randint(1, 14)), "returned", 0
        if kind == "returned_late":
            issue = t - timedelta(days=rng.randint(20, 90))
            due = issue + d14
            return issue, due, due + timedelta(days=rng.randint(1, min(20, (t - due).days))), "returned", 0
        if kind == "damaged":
            issue = t - timedelta(days=rng.randint(15, 85))
            return issue, issue + d14, issue + timedelta(days=rng.randint(3, 14)), "returned", 0
        if kind == "lost":
            issue = t - timedelta(days=rng.randint(30, 85))
            return issue, issue + d14, None, "lost", 0
        if kind == "renewed":
            k = rng.choice([1, 2])
            issue = t - timedelta(days=rng.randint(9, 14 + 7 * k - 1))
            return issue, issue + d14 + timedelta(days=7 * k), None, "active", k
        if kind == "active":
            issue = t - timedelta(days=rng.randint(0, 9))
            return issue, issue + d14, None, "active", 0
        due_offset = {"due_soon": rng.randint(0, 3), "overdue_1": -1, "overdue_30": -rng.randint(30, 45),
                      "overdue_other": -rng.randint(2, 29)}[kind]
        due = t + timedelta(days=due_offset)
        return due - d14, due, None, "active", 0

    def _pick_copy(self, code, issue, end):
        """A random copy of the branch that is free for the period and not lost/damaged/held."""
        for _ in range(40):
            c = self.rng.choice(self.copies[code])
            if c.status in ("available", "issued") and not self._busy(c.id, issue, end):
                return c
        return None

    def _pick_member(self, code, kind):
        """A random active ordinary student; active-type loans respect the per-student limit."""
        pool = [m for m in self.members[code] if m not in self.demo_members[code] and m.status == "active"]
        for _ in range(20):
            m = self.rng.choice(pool)
            if kind not in ACTIVE_KINDS or self.active_count.get(m.id, 0) < 2:
                return m
        return None

    def _finish(self, code, kind, loan, copy, member, due, ret) -> None:
        """Create the fine (and copy state) that belongs to a finished scenario."""
        rng = self.rng
        price = self.db.get(Book, copy.book_id).price
        if kind == "returned_late":
            status = rng.choices(["paid", "unpaid", "waived"], [50, 30, 20])[0]
            amount = late_fine(due, ret, price)
            if status == "unpaid" and self.unpaid.get(member.id, 0) + amount > 400:
                status = "paid"
            if amount > 0:
                self._fine(code, loan, member, amount, "late", status, ret,
                           waived_by=self.librarians[code].id if status == "waived" else None,
                           note="Waived: first offence" if status == "waived" else None)
        elif kind == "lost":
            status = rng.choice(["paid", "unpaid"])
            if status == "unpaid" and self.unpaid.get(member.id, 0) + lost_fine(price) > 400:
                status = "paid"
            self._fine(code, loan, member, lost_fine(price), "lost", status, due + timedelta(days=30))
        elif kind == "damaged":
            copy.status = "damaged"
            self.intervals[copy.id][-1] = (loan.issue_date, date.max)  # unusable from now on
            self._fine(code, loan, member, rng.choice([50, 100, 150, 250]), "damaged",
                       rng.choice(["paid", "unpaid"]), ret)

    def create_reservations_and_audit(self) -> None:
        """Ready and historical reservations, plus audit rows for recent issues."""
        rng, t = self.rng, self.today
        for code in cd.BRANCHES:
            lib_id = self.libs[code].id
            candidates = [c for c in self.copies[code] if c.status == "available"]
            rng.shuffle(candidates)
            used_books: set[int] = set()
            made = 0
            for copy in candidates:
                if made >= 4 or copy.book_id in used_books:
                    continue
                used_books.add(copy.book_id)
                member = self._ordinary_member(code, cap=None)
                copy.status = "reserved"
                self.db.add(Reservation(library_id=lib_id, book_id=copy.book_id, member_id=member.id, copy_id=copy.id,
                                        status="ready", ready_until=t + timedelta(days=rng.randint(1, 3)),
                                        created_at=datetime.combine(t - timedelta(days=4), time(11))))
                made += 1
            for status in ("fulfilled", "cancelled", "expired"):
                copy = rng.choice(self.copies[code])
                member = self._ordinary_member(code, cap=None)
                self.db.add(Reservation(library_id=lib_id, book_id=copy.book_id, member_id=member.id, status=status,
                                        created_at=datetime.combine(t - timedelta(days=rng.randint(20, 60)), time(9))))
        self.db.flush()
        recent = self.db.scalars(select(Loan).where(Loan.issue_date >= t - timedelta(days=30))).all()
        for loan in recent:
            self.db.add(AuditLog(library_id=loan.library_id, user_id=loan.issued_by, action="loan.issue", entity="loan",
                                 entity_id=loan.id, detail="seed history",
                                 created_at=datetime.combine(loan.issue_date, time(9))))


def print_logins(rows) -> None:
    """Print the demo login table."""
    print("\nDEMO LOGINS")
    print(f"{'role':<11}{'email':<36}{'password':<20}note")
    for role, email, pw, note in rows:
        print(f"{role:<11}{email:<36}{pw:<20}{note}")


def demo_login_rows(db: Session) -> list[tuple[str, str, str, str]]:
    """Rebuild the demo login table from the database (used when the seed has already run)."""
    rows = [("superadmin", "superadmin@example.com", SUPERADMIN_PASSWORD, "all branches")]
    for lib in db.scalars(select(Library).order_by(Library.id)):
        rows.append(("librarian", f"librarian.{lib.name.split()[0].lower()}@example.com", LIBRARIAN_PASSWORD, lib.name))
    notes = ["at the 3-loan limit", "blocked by unpaid fines above PKR 500", "normal: due soon + small fine", "no history"]
    for code, names in DEMO_STUDENTS.items():
        lib = db.scalar(select(Library).where(Library.code == code))
        for name, note in zip(names, notes):
            email = db.scalar(select(User.email).where(User.library_id == lib.id, User.full_name == name))
            rows.append(("student", email, STUDENT_PASSWORD, f"{lib.name}: {note}"))
    return rows


def seed(reset: bool = False) -> bool:
    """Seed the database; returns False (and does nothing) when it is already seeded and reset is off."""
    if reset:
        database.Base.metadata.drop_all(database.engine)
    run_migrations(database.engine)
    with database.SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(Library)):
            print("Database already seeded (use --reset to rebuild).")
            print_logins(demo_login_rows(db))
            return False
        s = Seeder(db)
        s.create_branches_and_staff()
        s.create_students()
        s.create_catalogue()
        s.create_library_documents()
        s.create_demo_cases()
        s.create_history()
        s.create_reservations_and_audit()
        db.commit()
        books = db.scalar(select(func.count()).select_from(Book))
        copies = db.scalar(select(func.count()).select_from(BookCopy))
        docs = db.scalar(select(func.count()).select_from(KnowledgeDocument))
        loans = db.scalar(select(func.count()).select_from(Loan))
        print(f"Seeded: {books} books, {copies} copies, {loans} loans, {docs} knowledge documents.")
        print_logins(s.logins)
    return True


def main() -> None:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description="Seed the LMS database with synthetic demo data.")
    parser.add_argument("--reset", action="store_true", help="drop all tables first and rebuild")
    parser.add_argument("--force", action="store_true", help="allow seeding a non-local database")
    args = parser.parse_args()
    if not is_local(settings.database_url) and not args.force:
        sys.exit("Refusing to seed a non-local database. Use --force if you are sure.")
    seed(reset=args.reset)


if __name__ == "__main__":
    main()
