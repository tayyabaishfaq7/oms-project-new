"""Seed catalogue definition: categories, subjects (with sub-topics) and title patterns for the 3 branches.

Every subject becomes 3 books (core / introductory / advanced) in each branch that carries it.
All titles and topics are original synthetic data.
"""

# Branch code -> (name, address, departments used for its students).
BRANCHES = {
    "CEN": ("Central Library", "Mall Road, Rawalpindi",
            ["English", "Urdu", "History", "Islamic Studies", "Computer Science", "Economics"]),
    "SCI": ("Science Library", "Science Block, University Campus, Rawalpindi",
            ["Computer Science", "Mathematics", "Physics", "Chemistry", "MBBS", "Software Engineering"]),
    "LAW": ("Law Library", "Court Road, Rawalpindi",
            ["LLB", "Economics", "Political Science", "International Relations"]),
}

# Title patterns by index: 0 = core book, 1 = introductory book, 2 = advanced book.
GENERIC = ("{b}", "{b}: A Beginner's Guide", "Advanced {b}")
HUMANITIES = ("{b}", "{b}: A Concise Introduction", "{b}: Sources and Debates")
URDU = ("{b}", "{b}: Intikhab", "{b} par Mutalea")
SELFHELP = ("{b}", "{b} Workbook", "The {b} Handbook")
CHILDREN = ("{b}", "{b} Activity Book", "More {b}")
LAWPAT = ("{b}", "{b}: Cases and Commentary", "Principles of {b}")

# (category, style key, default branches, title patterns, subjects)
# subject = (base title, four sub-topics separated by ';', extra branches)
CATEGORIES = [
    ("Computer Science", "textbook", ("SCI",), GENERIC, [
        ("Database Systems", "the relational model;SQL queries;normalization;transaction management", ("CEN",)),
        ("SQL", "SELECT statements;joins and subqueries;indexes;query tuning", ("CEN",)),
        ("Python Programming", "variables and control flow;functions;files and modules;small projects", ("CEN",)),
        ("Data Structures and Algorithms", "arrays and lists;trees and graphs;sorting;complexity analysis", ()),
        ("Operating Systems", "processes and threads;scheduling;memory management;file systems", ()),
        ("Computer Networks", "network layers;routing;transport protocols;network security basics", ()),
        ("Machine Learning", "supervised learning;model evaluation;neural networks;feature engineering", ()),
        ("Artificial Intelligence", "search strategies;knowledge representation;planning;intelligent agents", ()),
        ("Software Engineering", "requirements;design patterns;testing;project management", ()),
        ("Web Development", "HTML and CSS;JavaScript;web servers;building APIs", ()),
    ]),
    ("Mathematics", "textbook", ("SCI",), GENERIC, [
        ("Calculus", "limits;derivatives;integration;infinite series", ()),
        ("Linear Algebra", "vectors and matrices;linear systems;eigenvalues;vector spaces", ()),
        ("Probability and Statistics", "random variables;distributions;hypothesis testing;regression", ()),
        ("Discrete Mathematics", "logic and proofs;sets and relations;counting;graph theory", ()),
        ("Differential Equations", "first-order equations;linear systems;Laplace transforms;modelling", ()),
        ("Numerical Methods", "root finding;interpolation;numerical integration;error analysis", ()),
        ("Real Analysis", "sequences;continuity;metric spaces;uniform convergence", ()),
        ("Number Theory", "divisibility;congruences;prime numbers;cryptographic applications", ()),
    ]),
    ("Physics", "textbook", ("SCI",), GENERIC, [
        ("Classical Mechanics", "Newton's laws;energy and momentum;rotational motion;oscillations", ()),
        ("Electromagnetism", "electric fields;magnetic fields;Maxwell's equations;circuits", ()),
        ("Thermodynamics", "temperature and heat;entropy;heat engines;kinetic theory", ()),
        ("Quantum Physics", "wave functions;the Schrodinger equation;spin;atomic structure", ()),
        ("Optics", "reflection and refraction;lenses;interference;diffraction", ()),
        ("Astronomy", "the solar system;stellar evolution;galaxies;cosmology", ()),
        ("Nuclear Physics", "radioactivity;nuclear reactions;detectors;energy applications", ()),
        ("Waves and Oscillations", "harmonic motion;sound waves;resonance;wave interference", ()),
    ]),
    ("Medicine", "textbook", ("SCI",), GENERIC, [
        ("Human Anatomy", "the skeletal system;muscles;the nervous system;the circulatory system", ()),
        ("Human Physiology", "homeostasis;cardiac function;respiration;renal function", ()),
        ("Biochemistry", "enzymes;metabolism;proteins;nucleic acids", ()),
        ("Pharmacology", "drug action;dosage principles;antibiotics;adverse reactions", ()),
        ("Pathology", "cell injury;inflammation;neoplasia;disease mechanisms", ()),
        ("Microbiology", "bacteria;viruses;immunity;laboratory methods", ()),
        ("Community Medicine", "public health;epidemiology;vaccination programmes;health education", ()),
        ("First Aid and Emergency Care", "basic life support;wound care;fractures;emergency response", ()),
    ]),
    ("Literature", "humanities", ("CEN",), HUMANITIES, [
        ("The English Novel", "plot and structure;character;narration;social setting", ()),
        ("Poetry in English", "metre and rhythm;imagery;the sonnet;modern free verse", ()),
        ("Shakespearean Drama", "the tragedies;the comedies;stagecraft;language and verse", ()),
        ("Short Story Craft", "openings;tension;dialogue;endings", ()),
        ("Literary Criticism", "formalism;reader response;historical readings;postcolonial approaches", ()),
        ("World Literature in Translation", "translated epics;modern fiction;cultural context;translation choices", ()),
        ("Creative Writing", "finding ideas;drafting;revision;sharing your work", ()),
        ("Modern Drama", "realism;absurdist theatre;monologue;staging ideas", ()),
    ]),
    ("Urdu Adab", "urdu", ("CEN",), URDU, [
        ("Urdu Ghazal ki Riwayat", "the ghazal form;radif and qafiya;classical imagery;love and mysticism", ()),
        ("Jadeed Urdu Nazm", "free verse;themes of modern life;experiments with form;social concern", ()),
        ("Marsiya aur Qasida", "elegy tradition;praise poetry;rhetorical devices;historical background", ()),
        ("Urdu Afsana", "early short stories;partition stories;narrative technique;women writers", ()),
        ("Urdu Novel ka Irtiqa", "early novels;social reform;the modern novel;characterisation", ()),
        ("Urdu Tanqeed ke Usool", "critical schools;poetic analysis;prose criticism;method of reading", ()),
        ("Safarnama aur Khaka Nigari", "travel writing;personal sketches;style;humour and observation", ()),
        ("Urdu Mazah Nigari", "satire;wit;essays;parody", ()),
        ("Tareekh-e-Adab-e-Urdu", "origins of Urdu;literary movements;major periods;literary institutions", ()),
    ]),
    ("History", "humanities", ("CEN",), HUMANITIES, [
        ("History of South Asia", "early kingdoms;the sultanate period;regional cultures;the road to independence", ("LAW",)),
        ("The Mughal Empire", "imperial administration;art and architecture;land revenue;decline", ("LAW",)),
        ("The Pakistan Movement", "early political thought;the League;the 1940s;partition", ("LAW",)),
        ("Modern World History", "the world wars;the Cold War;decolonisation;globalisation", ()),
        ("Ancient Civilizations", "the Indus valley;Mesopotamia;Egypt;trade and writing", ()),
        ("The Colonial Period in India", "company rule;the 1857 uprising;colonial law;reform movements", ()),
        ("Islamic History", "the early caliphate;dynasties;scholarship;trade networks", ()),
        ("Economic History of the Subcontinent", "agriculture;trade routes;colonial economy;industrial growth", ()),
    ]),
    ("Islamic Studies", "humanities", ("CEN",), HUMANITIES, [
        ("Seerah of the Prophet", "early life;the Makkan period;the Madinan period;lessons for today", ("LAW",)),
        ("Tafseer Fundamentals", "principles of interpretation;major commentaries;themes;context of revelation", ("LAW",)),
        ("Hadith Sciences", "chains of narration;classification;major collections;critical method", ("LAW",)),
        ("Islamic Jurisprudence", "sources of law;schools of thought;reasoning;modern applications", ()),
        ("Islamic Ethics", "character;justice;family life;social duties", ()),
        ("Islamic Finance", "prohibition of interest;partnership contracts;sukuk;Islamic banking practice", ()),
        ("Comparative Religion", "major world faiths;sacred texts;dialogue;common values", ()),
        ("Islamic Civilization and Thought", "philosophy;science;education;reform thinkers", ()),
    ]),
    ("Self-Help", "selfhelp", ("CEN",), SELFHELP, [
        ("Time Management for Students", "planning your week;avoiding procrastination;study blocks;balance", ()),
        ("Study Skills and Memory", "note taking;active recall;exam preparation;concentration", ()),
        ("Public Speaking", "structuring a talk;voice and body;handling nerves;answering questions", ()),
        ("Building Good Habits", "small steps;cues and routines;tracking progress;recovering from setbacks", ()),
        ("Stress and Wellbeing", "sleep;exercise;mindfulness;asking for help", ()),
        ("Career Planning", "finding strengths;writing a CV;interviews;networking", ()),
        ("Personal Finance", "budgeting;saving;avoiding debt;first investments", ()),
        ("Leadership Basics", "listening;delegation;feedback;leading teams", ()),
    ]),
    ("Children", "children", ("CEN",), CHILDREN, [
        ("Bedtime Stories of the Valley", "a brave goat;the village well;moonlit walks;kind neighbours", ()),
        ("Animal Tales", "the clever crow;a lost elephant;friendship;sharing", ()),
        ("My First Science Book", "plants;water;the sky;simple experiments", ()),
        ("Learning Urdu Alphabets", "letter shapes;sounds;first words;simple rhymes", ()),
        ("Fun with Numbers", "counting;shapes;adding;number games", ()),
        ("Tales of Brave Children", "courage;honesty;helping others;trying again", ()),
        ("Poems for Little Readers", "rhymes;seasons;animals;family", ()),
        ("Colouring and Craft Book", "drawing;paper craft;colours;festivals", ()),
    ]),
    ("Law", "textbook", ("LAW",), LAWPAT, [
        ("Constitutional Law of Pakistan", "fundamental rights;federalism;the judiciary;constitutional amendments", ()),
        ("Criminal Law", "elements of offences;defences;punishment;criminal procedure", ()),
        ("Law of Contract", "offer and acceptance;consideration;breach;remedies", ()),
        ("Law of Torts", "negligence;nuisance;defamation;liability", ()),
        ("Family Law", "marriage;divorce;guardianship;inheritance", ()),
        ("Property Law", "ownership;transfer of property;easements;registration", ()),
        ("Jurisprudence", "schools of legal thought;rights and duties;sources of law;legal reasoning", ()),
        ("International Law", "treaties;state responsibility;human rights;dispute settlement", ()),
        ("Legal Research and Writing", "finding cases;citation;drafting;moot practice", ()),
    ]),
    ("Economics", "textbook", ("LAW",), GENERIC, [
        ("Microeconomics", "demand and supply;consumer choice;firms and costs;market structures", ()),
        ("Macroeconomics", "national income;inflation;monetary policy;fiscal policy", ()),
        ("Development Economics", "poverty;growth;aid and trade;institutions", ()),
        ("Economics of Pakistan", "agriculture;industry;the budget;external debt", ()),
        ("Banking and Finance", "central banking;credit;capital markets;risk", ()),
        ("International Trade", "comparative advantage;tariffs;exchange rates;trade agreements", ()),
        ("Econometrics", "regression;hypothesis tests;time series;data problems", ()),
        ("Public Economics", "taxation;public goods;welfare;government spending", ()),
    ]),
]

# Subjects that are poetry; their Roman Urdu glossary line mentions "shayari" so Roman Urdu queries match.
POETRY_SUBJECTS = {"Urdu Ghazal ki Riwayat", "Jadeed Urdu Nazm", "Marsiya aur Qasida"}

# Book price range (PKR) per category group, for realistic prices.
PRICE_RANGE = {"textbook": (1200, 6500), "humanities": (700, 3200), "urdu": (400, 1800),
               "selfhelp": (500, 2200), "children": (250, 900)}

PUBLISHERS = ["Meridian Press", "Indus Academic", "Margalla Books", "Kohsar Publications", "Lahore House of Learning",
              "Fort Road Press", "Bolan Educational", "Chenab Publishers"]
