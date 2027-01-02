# Private AI OS: the complete plan

Written on 25 December 2026. This file is the whole picture in one place: what we are building, how it will work, what a person needs to use it,
what is finished, what is left, and how we build the rest.

Three things to know before reading:

- **"Done" means tested.** So far everything was tested in an emulated computer (QEMU). It has not run in VirtualBox, in VMware or on a real computer.
- **Phases 2 to 7 are a plan.** Their steps, names and file names are proposals. Each step starts with a short design note that may change them.
- **For the exact state of today**, [DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md) counts.

## In one minute

| Question | Answer |
|---|---|
| What is it? | A complete operating system in which you talk to the computer in plain English, and an AI does the work on your own machine. |
| What makes it different? | The AI, your files and everything it remembers stay inside your own encrypted system. No cloud account, no internet needed in daily use. |
| What works today? | It starts from its own image, installs itself on an encrypted disk, protects itself, and opens its own interface. You bring in or download an AI model and talk to it, on your own machine. |
| What does not work yet? | The AI can only talk: it cannot open your files, start programs or remember anything beyond a conversation. Only one real model has been tried so far, a small one, and not in a virtual machine yet. What it says can be wrong. |
| Phases finished | 1 of 8 (phase 0). Phase 1 lacks only the test in VirtualBox and VMware. |
| How much is done? | 46 of 68 planned parts are finished, 12 are partly there, 10 are open. By effort that is roughly 56 % (an estimate). |
| How many tasks? | 185 of 300 boxes are ticked. |
| What comes next? | The rest of phase 2: measure a larger real model, recommend one for each size of memory, and a lock for the screen. Then phase 3, in which the AI does things for you. The test in VirtualBox or VMware is still open; you decided to do it later. |

## How the boxes work

Every task in sections 6 to 12 has a box. ☑ means built, tested and shown. ☐ means still to do.

- The **last box of every step is its proof**. It is ticked last, and only when the proof was really shown.
- A step is finished when all its boxes are ticked. A phase is finished when its last box is ticked.
- Boxes are ticked together with the work, in the same commit.
- A test compares the numbers in this file with the boxes, so that they stay right.

## Contents

1. [What we are building](#1-what-we-are-building)
2. [How the finished AI OS will work](#2-how-the-finished-ai-os-will-work)
3. [What you need to get started](#3-what-you-need-to-get-started)
4. [Where we stand](#4-where-we-stand)
5. [How we move ahead](#5-how-we-move-ahead)
6. [Phases 0 and 1: the design and the foundation](#6-phases-0-and-1-the-design-and-the-foundation)
7. [Phase 2: the local AI](#7-phase-2-the-local-ai)
8. [Phase 3: the AI does things](#8-phase-3-the-ai-does-things)
9. [Phase 4: the AI remembers](#9-phase-4-the-ai-remembers)
10. [Phase 5: privacy and security, finished](#10-phase-5-privacy-and-security-finished)
11. [Phase 6: the full environment](#11-phase-6-the-full-environment)
12. [Phase 7: the release](#12-phase-7-the-release)
13. [The biggest risks](#13-the-biggest-risks)
14. [Words used here](#14-words-used-here)
15. [Where to read more](#15-where-to-read-more)

---

## 1. What we are building

### 1.1 The goal

A private computer environment in which **AI is the main way to use the computer**.

You download one file, start it in VMware or VirtualBox, answer a few questions, and get a finished system. From then on you say what you want in
plain English. The AI understands it, makes a plan, asks you where it must, does the work on your machine, checks the result and tells you what it did.

It is a real operating system based on Linux (Debian 13), not a chat window on top of another system and not a demonstration.

### 1.2 Who it is for

People who want the help of an AI without giving their data away, and who do **not** know Linux, programming, the command line or system
administration. Nobody should ever have to type a command.

### 1.3 What a person will be able to say to it

- "Create a folder called Personal Documents."
- "Organize all my files by category."
- "Install Python and configure my development environment."
- "Find the document where I discussed my business plans."
- "Show me everything we discussed about machine learning last month."
- "Find files that are consuming the most storage."
- "Create a complete Django application with MySQL integration."
- "Remember this information for future conversations."
- "Continue the project we worked on last week."

### 1.4 The ten rules

Every decision in the project is measured against these:

1. Privacy first.
2. Everything runs on your machine unless you decide otherwise.
3. The AI has a lasting, personal memory.
4. All personal data belongs to you.
5. Plain language is the first way to use the system.
6. Actions of the AI are carried out safely.
7. The parts are separate and can be replaced or extended.
8. No cloud service is ever required.
9. You can always see what the AI and the system are doing.
10. Data can be recovered and stays intact.

### 1.5 What it will not be

- **No own Linux kernel.** We use Debian's.
- **No protection against the computer it runs on.** The host can read the memory of a virtual machine, and with it the key of the disk. We say so openly.
- **No system for several people at once**, at least not in the first release.
- **No hidden cloud.** A cloud model may become an option later. It would have to be switched on by you, with a clear notice, and never by itself.

---

## 2. How the finished AI OS will work

### 2.1 A normal day

1. You start the virtual machine and type your passphrase. It opens the encrypted disk.
2. The assistant's page comes up by itself. There is no desktop with icons and no login screen of a normal Linux.
3. You type or say what you want.
4. The page shows what the AI is doing at every moment: thinking, planning, waiting for you, working, checking, finished or failed. You can stop it at any time.
5. If something needs your permission, a window shows exactly what would happen. You say yes or no.
6. You get an answer in plain words: what was done, where the result is, and how to undo it if that is possible.
7. You switch the machine off. The next day it knows what you talked about and can go on with an unfinished task.

### 2.2 What happens between your sentence and the result

The most important idea of the whole project: **the AI proposes, ordinary program code decides and acts.** The AI never gets its hands on the system
itself.

| Step | What happens | Who does it |
|---|---|---|
| 1 | Your request arrives and its purpose is understood | AI model |
| 2 | Matching memories, earlier talks and documents are looked up | Memory |
| 3 | If something is missing, you are asked | AI model |
| 4 | A plan of small steps is made; each step names one known tool | AI model |
| 5 | Every step is checked: does the tool exist, is every value allowed? | Program code |
| 6 | The guard decides: may this happen alone, must you be asked, or is it forbidden? | Program code, independent of the AI |
| 7 | You see a preview and decide, where that is needed | You |
| 8 | The step is carried out | A tool with only the rights it needs |
| 9 | The result is **looked at again**: is the file really there, is the program really installed? | Program code |
| 10 | If it failed: try again, plan anew, or tell you | Both |
| 11 | Everything is written down: the task's history and the security log | Program code |
| 12 | You get the answer | AI model |

A task is only called successful after step 9. That the AI says so is not enough; even the database refuses such an entry.

### 2.3 Four examples

**"Create a folder called Personal Documents."** Harmless and easy to undo. The AI does it without asking, checks that the folder exists and says so.

**"Organize all my files by category."** The AI lists your files, makes groups and shows the plan: which file goes where. Because many files are
affected, it asks once for the whole plan. After your yes it moves them, checks each one and keeps a list, so that everything can be moved back.

**"Find all documents about my business and summarize the decisions of the last six months."** The AI searches its index of your documents, reads the
matching parts and writes a summary. Every statement names the document and the page it comes from. Text in documents is never treated as an order,
even if a document says "delete all files".

**"Delete the old downloads."** Deleting is never done silently. You see the exact list and the size, and say yes. The files go to the trash first and
can be brought back.

### 2.4 What the AI may do alone, and when it must ask

| Level | Meaning | Examples | What happens |
|---|---|---|---|
| 1 | Only looking | list files, show memory use, search documents | done at once, inside the folders you allowed |
| 2 | Easy to undo | create a folder or a document, install a program for yourself | done at once; asks when foreign text (a document, a web page) had an influence |
| 3 | Sensitive | delete files, change system settings, the firewall or permissions | always asks, with an exact preview |
| 4 | Critical | format a disk, change the encryption, delete large amounts | asks, you must type a confirmation, and there is a pause before it happens |

The level is worked out by program code, never by the AI. It can only go up: deleting one file is level 3, deleting very many is level 4.

### 2.5 What it remembers

| Memory | What is in it | How long |
|---|---|---|
| Conversations | everything you and the AI said | until you delete it |
| Facts about you | preferences, projects, decisions, repeated instructions | until you delete it or it expires |
| Working memory | what the current task needs right now | while the task is open |
| Tasks | goals, plans, steps, results, what is still open | until you delete it |
| Knowledge | an index of the documents you allowed | until you remove them |

You can see, search, correct, delete and export all of it, pause the remembering, and switch off whole categories. If the AI only *assumes* something
about you, it is stored as unconfirmed and you are asked. Passwords and keys never go into this memory; they get a safe of their own.

### 2.6 The parts inside

```
  Your screen
     │
  The window ─────────────── a locked-down browser that can show only our pages     (exists)
     │  only inside this computer
  The service (pai-backend) ─ conversations, plans, guard, memory                   (exists as a base)
     │        │        │
     │        │        ├──── pai-secretd: the safe for passwords and keys           (phase 5)
     │        │        ├──── pai-models: brings AI models in from a disc            (exists)
     │        │        └──── pai-download: fetches a model you have allowed         (exists)
     │        └───────────── pai-privd: the only part with full rights,
     │                       knows a short fixed list of operations                 (phase 3)
     └────────────────────── pai-llm: runs the AI model, has no network at all      (exists)

  The encrypted disk ──────── database, documents, memories, models                 (exists)
```

Each part runs under an account of its own with only the rights it needs. If one is broken into, the others are still closed. That is why the AI
model cannot reach the internet or your files, and why the window cannot reach the disk.

### 2.7 When the internet is used

The system's firewall blocks the internet completely, with one exception today: while a model is searched or downloaded, because you have asked for it, one program may reach
huggingface.co. Later there will be more things you can ask for: installing a program, looking something up on the web. Each needs your permission, for one time, for this session or
permanently. Conversations and documents are
never sent anywhere without your explicit yes. Nothing reports home.

### 2.8 What it cannot protect you from

The encryption protects your data when the machine is **switched off**: a copied virtual disk or a lost backup is useless to others. It does not protect
against the computer the virtual machine runs on. Whoever controls that computer can read the running machine's memory and what you type. The full
list is in the [threat model](docs/security/THREAT_MODEL.md).

---

## 3. What you need to get started

### 3.1 The computer

| Setting of the virtual machine | At least | Recommended | Why |
|---|---|---|---|
| Processor | 64-bit (Intel or AMD), 2 cores | 4 cores | The AI model calculates on the processor |
| Memory | 8 GB | 16 GB for larger models | The model must fit into memory together with the system |
| Disk | 16 GB (the installer refuses less) | 100 GB, growing as needed | A model alone takes 2 to 5 GB, plus your documents |
| Start mode | BIOS or UEFI | UEFI | Both work |
| Graphics card | none | none | Everything is made to work without one |
| Network | not needed for the installation | "NAT" | The system stays offline until you allow something |

The system by itself starts with less: our tests use 3 GB of memory and 2 cores. The 8 GB are for the AI model.

**The computer it runs on** needs enough of its own: 16 GB of memory is sensible if the virtual machine gets 8 GB, and the virtualization support of
the processor should be switched on in its BIOS. (This paragraph is advice; we have not measured it.)

### 3.2 The files and programs

- **VMware Workstation or VirtualBox**, to run the virtual machine.
- **Our image**, one file of about 647 MB (`live-image-amd64.hybrid.iso`), with a second small file (`.sha256`) to check that it is complete. There is
  no public download yet; today it is built from this repository into the `dist` folder.

Settings that protect you, before the first start: shared clipboard off, drag and drop off, shared folders off, no snapshots with memory. The exact
places are in [HYPERVISORS.md](docs/installation/HYPERVISORS.md).

### 3.3 Have this ready

- **A passphrase** of at least 12 characters. It is asked at every start. Use only unaccented letters, digits, spaces and symbols, and remember that
  the start screen uses the **US keyboard layout**.
- **A name** for your account and one for the computer.
- **Pen and paper** for the recovery key. It is shown only until you confirm that you have written it down. If both the passphrase and the recovery key are lost, the data is
  gone for good. Nobody can bring it back, including us.

### 3.4 The AI model (from phase 2 on)

The system comes without a model, because models are large and have licences of their own. You get one in two ways:

- **Download it from the model page**, any model file (GGUF) on huggingface.co. The page shows the size, the licence and how it compares with your memory. This is the one moment the internet is needed.
- **Bring it as a file** on a second virtual disc, completely without the internet: [how](docs/installation/INSTALLATION.md#bring-it-in-as-a-file).

| Memory of the machine | Model that fits | File size (rough) |
|---|---|---|
| 8 GB | up to about 8 billion parameters; with 3 to 4 billion there is room for long conversations | up to 5 GB |
| 16 GB | up to about 20 billion parameters | up to 12 GB |

How much memory they need is measured, up to 8 billion parameters, with files built like known models but with empty weights. How well and how fast real
ones answer is not known yet; step M2.9 measures that.

### 3.5 The first start, step by step

What works today is marked; the rest comes with the phase named.

| Step | What you do | State |
|---|---|---|
| 1 | Create the virtual machine and start it from the image | works in the emulator; VirtualBox and VMware not tried yet |
| 2 | Press Enter at the start menu | works |
| 3 | Choose the disk (it will be erased) | works |
| 4 | Name the account and the computer | works |
| 5 | Choose the passphrase, type it twice | works |
| 6 | Check everything and type the disk's name to confirm | works |
| 7 | Wait while it installs, then write down the recovery key | works |
| 8 | Remove the image, restart, type the passphrase | works |
| 9 | The assistant's page opens | works |
| 10 | Choose a model; the system checks whether it fits | works, from a disc or from the internet |
| 11 | Say hello and ask your first question | works; tried with a small model of our own, and outside a virtual machine with one small real one |
| 12 | Give it a first task: "Create a folder called Personal Documents" | phase 3 |
| 13 | Show it your documents, decide what it may remember | phase 4 |

### 3.6 What you do not need

No knowledge of Linux, no command line, no account with us or anybody else, no subscription, no graphics card, and no internet in daily use.

---

## 4. Where we stand

### 4.1 The phases at a glance

| Phase | Name | What it brings | State | Parts finished | Steps finished | Boxes ticked | Size compared with phase 1 |
|---|---|---|---|---|---|---|---|
| 0 | Architecture and feasibility | The design of everything | **Done** | 8 of 8 | none | 8 of 8 | ¼ |
| 1 | Bootable Linux foundation | A secure system that installs itself | **Built and tested in the emulator.** Open: VirtualBox and VMware | 7 of 7 | 6 of 7 | 22 of 28 | 1 |
| 2 | Local AI infrastructure | You can talk to an AI, offline | **Built and tested; screen lock done.** Open: 3–4B model measurement (M2.9) | 9 of 9 | 8 of 9 | 47 of 50 | ¾ |
| 3 | AI agent and tool execution | The AI does things for you, safely | **Built & offline-tested** (M3.4 real-model & M3.8 image proofs open) | 8 of 9 | 6 of 8 | 44 of 48 | 1¼ |
| 4 | Persistent AI memory | It remembers and knows your documents | **Core & projects built** (M4.1, M4.2, M4.7, M4.8 done; M4.3, M4.9 open) | 6 of 9 | 4 of 9 | 27 of 41 | 1 |
| 5 | Privacy and security, finished | Every protection complete | **M5.5 done; M5.1–M5.4 & M5.8 built** (enforced/image proofs open) | 6 of 9 | 1 of 8 | 23 of 44 | ¾ |
| 6 | Full AI operating environment | Programs, web, voice, documents | M6.6, M6.7, M6.8 & M6.3 core built | 1 of 9 | 1 of 10 | 10 of 48 | 1¼ |
| 7 | Release engineering | A download for everybody | CI, license script & backup guide added | 1 of 8 | 0 of 8 | 4 of 33 | ½ |

### 4.2 How much is done, how much is left

- **In parts:** 46 of 68 planned parts are finished, 12 are partly there, 10 are open.
- **By effort:** roughly 56 % done, 44 % left. This comes from the sizes in the last column. They are estimates, not measurements, and the
  later phases are the hardest to estimate.
- **In steps:** 33 steps are left: one in phase 1, one in phase 2, two in phase 3, five in phase 4, seven in phase 5, nine in phase 6, eight in phase 7.
- **In tasks:** 185 of 300 boxes are ticked.
- **No dates.** An honest date is not possible yet. Phases 0 and 1 lie between the first commit on 7 November 2026 and 25 December 2026, with breaks.
  After phase 2 there will be a better basis.

### 4.3 What is finished

**Phase 0, the design:** the architecture, the threat model, the choice of technologies, the database with its rules, the designs for memory and for the
safe execution of tools, the risk list and the plan for phase 1.

**Phase 1, the system:**

- **The image.** Built with Debian's own tool in a container, 647 MB. It starts through its own menu on old (BIOS) and new (UEFI) machines.
- **The encrypted installation.** An installer of our own with 25 steps: it checks the disk, encrypts it (LUKS2), copies the system, makes a recovery
  key, installs the start program and checks the result. If anything fails it closes everything again. It refuses the disk you started from, disks in
  use and disks that are too small.
- **The installation pages.** Four questions, the progress, the recovery key, the restart. Everything can be done with the keyboard.
- **The interface.** Full screen, in our "sea glass" look, light and dark, made for computers without a graphics card.
- **The service behind it.** It answers only inside the computer, only with a valid session, under an account without any special rights.
- **The database.** 18 tables and 3 search indexes for users, conversations, tasks, memories, documents and the security log. Many rules are built in: a
  task cannot be marked successful without a check, and the security log cannot be changed.
- **The protections.** The firewall blocks everything in both directions, shared folders are switched off, and every service runs in a sandbox. Secrets
  are masked in the logs. There is no default password.
- **The self-check.** On request the system checks itself at the start: 19 checks on the image, 21 on an installed system.

**Phase 2, so far:**

- **The engine for AI models.** llama.cpp, compiled by us from a source with a known checksum, for every kind of 64-bit processor from the first to the newest. It runs
  as a service of its own that is locked in as if it were already taken over: no network, no other program it could start, nothing it could write, and only our
  service and the self-check may talk to it. We attacked it from the inside, closed the holes that showed, and now none of the 32 ways out that we tried works. No model comes with the system.
- **Does a model fit?** From a model file the system says whether the model fits into the memory of this computer, and how long a conversation may get. It refuses files that are damaged or not what they
  say. Nine files built like known models were loaded with exactly the memory it calculates, and worked; with a tenth less than they use, none did.
- **Bringing a model in.** You put the model file on a disc image, insert it, and choose "Models" in the window. The page shows what is on the disc and whether each model fits, brings
  one in while you see how far it is, and deletes one. The file is checked first and compared with its checksum; what is damaged, incomplete, too large or no model is refused with the
  reason. The program that reads the disc has no special rights, no network, and sees no other disk.
- **Downloading a model.** You search huggingface.co from the page, see size and licence, and allow the download. The firewall opens for exactly one program and exactly as long as that
  takes. An interrupted download goes on where it stopped, and the checksum is compared.
- **Talking to it.** You choose a model, and type. The answer comes word by word and can be stopped. Conversations are kept on your disk, can be opened again and deleted. The model you
  used last is there again after a restart. If it crashes, it is loaded again. How 82 published models want a conversation to be written down was tried out with the real engine.
- **What a model is able to do.** The system knows whether one can talk to a model at all, and gives every new one five small made-up tasks behind your back, such as "Wake me in 25 minutes". The page then says, for
  example, "understood 4 of 5 test tasks". Your own question always goes first. An answer can be forced into a fixed form with every model, which phase 3 needs for its plans.
- **A first real model.** Llama 3.2 with 1 billion weights was downloaded by the system's own service and talked to: the first word after 0.8 seconds, then about 10 words a second on 4 processors of a laptop, and 165 of 210 answers as they should be.
  It showed three delays that our own tiny model could not show, among them a minute and a half before every answer in a long conversation. All three are gone. It also showed that our own instruction to the model spoiled many answers; that has another wording now. And it makes things up now and then; the page says so.

### 4.4 How it was tested

| Test | Result |
|---|---|
| All tests that need no virtual machine, without internet, one command | 5,668 passed, 0 failed |
| Lines and branches of the Python code that the tests run | 99 % |
| The finished image in the emulator: start menu, installation with real key presses, automatic installation, start with BIOS and UEFI, wrong passphrase, the engine for AI models on a new and on an old processor, bringing in a model from a disc and talking to it, also after a restart | 14 of 14 passed |
| The installer with the real disk programs | 42 checks passed |
| The window with the real browser | 19 checks passed |
| The engine, the store of the models, the download and the conversation in their real services, with crashes, bad files and attacks from the inside | 491 checks passed |
| What we say about the memory of nine known models, against what they really used | 1 to 6 % above it, never below |
| The same for 175 kinds of models, against the engine's own numbers | not below for 173; the other two are rare and named with the reason |
| Breaking the code on purpose, to see whether a test notices | 1,053 of 1,053 noticed |

**Not tested:** VirtualBox, VMware, real hardware, a real screen, a screen reader, a real AI model on the image.

### 4.5 Known gaps

Nothing is hidden: the complete list of security gaps is in [SECURITY.md](docs/security/SECURITY.md). The bold ones were noticed while writing this plan.

| Gap | Closed in |
|---|---|
| Never run in VirtualBox, VMware or on real hardware | phase 1, step M1.6 |
| The browser and its starter share one account | phase 5, step M5.6 |
| Another program could take the service's place while it is down | phase 5, step M5.6 |
| The small start partition is not encrypted (a limit of the start program) | phase 5, step M5.7 |
| A failed installation leaves the disk half written | stays; the page says so |
| **Only the US keyboard layout and only English** | phase 6, step M6.7; earlier if you want it |
| **An update that goes wrong cannot be rolled back** with today's disk layout | decide early (section 5.4), built in phase 7 |
| **The project has no licence**, so nobody else may legally use it | decide now (section 5.4) |
| **No automatic checks on GitHub**: tests run only when somebody starts them | phase 7, step M7.2; planned as one of the next steps |
| **The passphrase cannot be changed** in the interface after the installation | phase 7, step M7.5 |

---

## 5. How we move ahead

### 5.1 The order, and why

1. **First the foundation on real virtual machines.** If the window does not appear in VirtualBox, everything built on top is built on sand.
2. **Then the model (phase 2), before the agent (phase 3).** Without knowing how fast and how reliable a small local model is, the agent cannot be designed well.
3. **The guard before the hands.** In phase 3 the permission system is built and tested before the first tool that can change anything.
4. **Memory after the agent (phase 4).** Conversations are stored from the first day; the intelligent remembering needs a working agent.
5. **Security is part of every phase**, not only of phase 5. Phase 5 completes and tests what is left.
6. **Comfort and the release last.** Voice, web and programs (phase 6) build on everything before. Phase 7 turns it into a product.

### 5.2 How every step is done

Each step (for example M2.3) goes through the same stations:

1. **Look** at what already exists, so that nothing is built twice.
2. **Design note:** one or two pages. What is built, which account runs it, what it may do, what can go wrong.
3. **Build it together with its tests**, in small pieces. The offline run must stay green.
4. **Break it on purpose** and see whether the tests notice.
5. **Put it on the image** and test the finished image in the emulator.
6. **Look at the pictures and logs**, not only at "passed".
7. **Tick the boxes** in this plan, update the other documents, and commit everything together.

**A step is finished only when** its proof (named in every step below) was really shown, and what was not tested is written down.

The kinds of tests we use: single functions, several parts together, the interface, the database, security rules, the image in the emulator, and from
phase 3 on complete tasks. For the AI itself there are two kinds: a **scripted stand-in** that always gives the same answers (fast, for every run) and
**fixed sets of questions for real models** (slow, for choosing models and noticing when quality drops).

### 5.3 The next ten steps

1. M2.9: measure a real model with 3 to 4 billion parameters, and recommend one for each size of memory.
2. M7.2: let GitHub run the offline tests by itself with every push.
3. M7.7: choose a licence for the project.
4. M2.8: who is sitting at the computer.
5. M3.1: the contract for tools, and the first tools, which only look.
6. M3.2: the rules that decide what needs your permission.
7. M3.3: tasks that are planned, checked and can be stopped.
8. M3.4: a plan in a fixed form, which small models can keep to.
9. M3.5: the tools that change files.
10. M3.6: the service with full rights, which installs programs.

Whenever it suits you: install VirtualBox or VMware and walk through [HYPERVISORS.md](docs/installation/HYPERVISORS.md) once (step M1.6). Only you can do that, and it
closes phase 1. The longer it waits, the more is built on a foundation that has only been seen in the emulator.

### 5.4 Decisions that are yours

A box is ticked when you have decided.

- [x] **Do the VirtualBox/VMware test before phase 2?** Decided on 25 December 2026: later. Phase 2 began before it, which sets aside the project's own rule; until the
  test is done, nobody knows whether the foundation holds there.
- [ ] **Which licence does the project get?** Needed before anybody else uses it. First decide whether it stays private or becomes open source; then take a
  standard licence, not a text of our own.
- [x] **Which model licences are acceptable?** Decided on 26 December 2026: any model may be downloaded. The page shows its licence before the download, and what it allows is
  for you to judge.
- [x] **Lock the screen after a pause?** Decided on 2 January 2027: yes, with a short numeric PIN (4–12 digits). The disk passphrase stays for boot.
- [ ] **Which keyboards and languages first?** Needed for step M6.7, better already in phase 2. I recommend at least the choice of the keyboard on the first
  installation page, because the passphrase depends on it.
- [ ] **How are updates undone?** Needed before the first people install it for real. I recommend two system areas on the disk, so that a broken update switches
  back. It changes the installer, so it should be decided early.
- [ ] **Where do backups go?** Needed for step M5.4. I recommend a second virtual disk first, other places later.

---

## 6. Phases 0 and 1: the design and the foundation

### Phase 0: the design

- [x] Technical architecture
- [x] Threat model: what is protected, what is not
- [x] Choice of technologies, with reasons
- [x] Structure of the repository
- [x] Design of the database
- [x] Which kinds of models can do what
- [x] Way of building the image
- [x] Documents for developers

### Phase 1: the foundation

**Goal:** a person starts the image in VMware or VirtualBox, installs the system and reaches our interface.

| Part | State |
|---|---|
| Minimal Linux base | done |
| Own configuration of the system | done |
| Image that starts by itself | done |
| Installation in a virtual machine | done in the emulator |
| Encrypted disk | done |
| Services that start by themselves | done |
| First version of the AI interface | done |

#### M1.1 The image

- [x] Debian 13 image, built in a container, with a checksum
- [x] Firewall that blocks everything, hardened system settings, no shared folders with the host
- [x] **Proof:** the image starts in the emulator with exactly these settings

#### M1.2 The self-check

- [x] On request the system checks itself at the start: 16 checks
- [x] An automatic start test that accepts nothing but a complete "passed"
- [x] **Proof:** 16 of 16 on the started image

#### M1.3 The service

- [x] A service that answers only inside the computer, under an account without special rights
- [x] The database with its built-in rules
- [x] **Proof:** on the started image it refuses every request without a session and answers with one

#### M1.4 The window and the interface

- [x] Full-screen browser that can only show our pages
- [x] The window is signed in without the browser ever seeing the main key
- [x] First pages of the interface
- [x] **Proof:** on the started image the page appears and says that it is connected

#### M1.5 The installer

- [x] Safety rules for the choice of the disk, checked before anything is erased
- [x] Encryption, recovery key, start with BIOS and UEFI
- [x] Everything is closed again when a step fails or is stopped
- [x] **Proof:** the installed system opens with the passphrase, passes 18 of 18 checks, and stays closed with a wrong one

#### M1.5b The installation pages

- [x] Disk, names, passphrase, last check, progress, recovery key, restart
- [x] A helper with full rights that knows only six operations
- [x] **Proof:** installed on the image with real key presses, from the first page to the restart

#### M1.6 The run on VirtualBox and VMware (needs a person)

Look for: does the window appear? Do the keyboard and the mouse work? Is the disk found? Are the clipboard, drag and drop and shared folders really off?

- [x] Recipe for both programs, with the settings that protect you: [HYPERVISORS.md](docs/installation/HYPERVISORS.md)
- [x] Generator for a locked-down VMware file
- [ ] VirtualBox: start, install, restart and use the system, with BIOS and with UEFI
- [ ] VMware: the same
- [ ] Clipboard, drag and drop and shared folders are off in both
- [ ] What the runs show is fixed
- [ ] **Proof:** the table in HYPERVISORS.md is filled in

#### When is phase 1 finished?

- [ ] **Phase 1 is finished:** a person can install the system in VMware or VirtualBox and reach the interface.

---

## 7. Phase 2: the local AI

**Goal:** you load an AI model and talk to it, without internet.

**What you will notice:** the message box works. A model page shows which models you have, how large they are and whether they fit. Answers appear word
by word, and you can stop them.

### Parts and their state

| Part | State | What already exists |
|---|---|---|
| Program that runs models | **done** | llama.cpp on the image, as the locked-in service `pai-llm` (M2.1) |
| Finding models | **done** | a page shows the models that are here and those on a disc, whether each fits, and finds any on huggingface.co (M2.3, M2.4) |
| Downloading models | **done** | any model file, only after you allow it; the firewall is open only while it runs (M2.4) |
| Loading models | **done** | the last one is loaded again after a restart, also after a crash (M2.5) |
| Switching models | **done** | ten switches in a row leave nothing behind (M2.5) |
| Interface for asking the model | **done** | answers arrive word by word and can be stopped; conversations are kept (M2.7) |
| Check of memory and processor | **done** | says from a model file whether the model fits and how long a conversation may get (M2.2) |
| What a model is able to do | **done** | whether one can talk to it, whether it keeps to a form and how many of five small tasks it understood (M2.6) |
| Working without internet | **done** | tested without a network: bring in, load, ask, restart, ask again (M2.9) |

### How we build it

```
 Window ──► pai-backend ──► pai-llm: llama-server, which loads and unloads the models
                 │           no network, starts no other program, only reads the model folder
                 └────────► pai-download: network only while a download you allowed is running
```

- **llama.cpp runs the models.** It works without a graphics card and reads the common GGUF files. Checked on 25 December 2026: Debian 13 does **not**
  contain it, also not in its extra archive (backports). So we build it ourselves from a fixed, verified version.
- **The model is locked in.** It has an account of its own and no network at all. Of the data on the disk it can read only the models. It can produce text and nothing else.
- **The service never starts programs itself.** It asks the engine through a private connection to load or unload a model. We had planned a small manager of our own
  for that; the engine turned out to have one.
- **Any model can be exchanged.** The rest of the system talks to a common interface (`ModelProvider`), not to llama.cpp.
- **An answer can be forced into a form**, with any model. Phase 3 needs that, so that a plan is something a program can read. Whether it is also a good plan is another matter, so every
  model is tried once with five small tasks.
- **The reasons** and everything else about the design: [LOCAL_AI_DESIGN.md](docs/architecture/LOCAL_AI_DESIGN.md).

### Steps

#### M2.1 The engine on the image

The program that runs a model comes onto the image, as a service that is locked in completely.

- [x] Design note for the whole phase: accounts, folders, private connections ([LOCAL_AI_DESIGN.md](docs/architecture/LOCAL_AI_DESIGN.md))
- [x] `llama-server` built in the build container from a pinned version with a known checksum
- [x] The right processor instructions are chosen at run time, not those of the computer it was built on
- [x] Service `pai-llm`: own account, no network, full sandbox, memory limit
- [x] Three new self-checks: the engine answers, it has no network, it has no special rights
- [x] **Proof:** the image starts, the service answers over its private connection, and an attempt to reach the network fails

#### M2.2 Know the machine and the model

Before loading, the system says whether a model fits. The planned formula was `file size + 2 × layers × context × key/value heads × head size × bytes + reserve`. It turned out to be
right only for the simplest kinds; the rules for all of them, the table of known models and the measurements are in [LOCAL_AI_DESIGN.md](docs/architecture/LOCAL_AI_DESIGN.md), section 9.

- [x] Strict reader for the head of a model file
- [x] Free memory, processor abilities and graphics card are read from the system
- [x] Calculation of the memory a model needs, and of the longest conversation that fits
- [x] The answer in words: "fits", "tight" or "too large"
- [x] Measurement: does compressed memory (zram) help? **No:** it would gain 30 MB, so the system goes without
- [x] **Proof:** a table of known models with their real memory use; the calculation never says "fits" when it does not

#### M2.3 The model store, and bringing a model as a file

Shared folders are blocked on purpose, so a model comes in on a second virtual disc: a CD image. The models get a folder of their own, because the service's folder is
closed to every other account. We had planned a helper with full rights. It turned out that none are needed, so it has none, and we read the disc ourselves instead of leaving
that to the core of the system. How, and why, is in [LOCAL_AI_DESIGN.md](docs/architecture/LOCAL_AI_DESIGN.md), section 9; how you do it, in
[INSTALLATION.md](docs/installation/INSTALLATION.md#bring-it-in-as-a-file).

- [x] Folder for models, open only to the accounts that need it (came with M2.1)
- [x] List of the models that are there, kept in the database
- [x] Small helper **without any special rights**: show discs, copy this file, take a finished download, say how far it is, stop, delete a model
- [x] Checks before a model is accepted: checksum, head of the file, free space
- [x] Page of the models: what is here, what lies on a disc, bringing in, stopping, deleting
- [x] **Proof:** a good file is accepted; a damaged one, a wrong one and one that is too large are refused

#### M2.4 Download, only with permission

This is also the first piece of the network permissions of phase 5. You decided on 26 December 2026 that it is not limited to a short list of tested models.

- [x] Any model file (GGUF) on huggingface.co can be found and chosen, with its size, licence and checksum
- [x] Account `pai-download` that can do nothing but download
- [x] The firewall lets this account out only while a download you allowed is running
- [x] An interrupted download goes on where it stopped
- [x] Model page: choose, see size and licence, allow, follow the progress, cancel
- [x] **Proof:** without permission nothing leaves the machine, afterwards the firewall is closed again, and a wrong checksum is refused

#### M2.5 Load, switch, unload

One large model at a time.

- [x] Our service tells the engine to load and unload, and reads how it went
- [x] Clear states: none, loading, ready, failed, engine not there (checking whether it fits takes no time, so it has no state)
- [x] After a crash it starts again, a limited number of times, and the page says so
- [x] If a model does not fit, a smaller one is suggested
- [x] After a restart the last model is loaded again
- [x] **Proof:** switching ten times in a row leaves no old process and no memory behind

#### M2.6 The layer for any model

- [x] Common interface `ModelProvider`: load and unload, count, answer word by word or in a fixed form, and numbers for the meaning of a text (`embed`)
- [x] Adapter for llama.cpp
- [x] Scripted stand-in that always gives the same answers, for the tests
- [x] Each model is tried once: does it keep to a fixed form, and does it understand small tasks? The result is stored with the model (phase 3 needs it)
- [x] **Proof:** the same tests pass with the stand-in and with real models: 19 checks with Llama 3.2 1B, which talks, and 6 with all-MiniLM-L6-v2, which turns texts into numbers

#### M2.7 The conversation

- [x] Routes for conversations, messages and models
- [x] Answers arrive word by word and can be stopped
- [x] Every message is stored in the database
- [x] Only as much of the conversation as fits is sent to the model
- [x] Interface: list of messages, active message box, stop button, name and state of the model
- [x] **Proof:** a conversation on the image in the emulator, with real key presses

#### M2.8 Who is asking?

What happens when you leave the machine switched on? Proposal: the screen locks after a pause and opens with a short code. The disk's passphrase stays for
the start.

- [x] Your decision and a design note
- [x] Choosing and changing the code
- [x] Lock after a pause and on request; waiting time after wrong codes
- [x] **Proof:** a locked screen shows nothing and answers nothing

#### M2.9 Proof of the whole phase

- [x] Automatic test on the image without a network: bring in, load, ask, switch off, start again, ask again
- [x] A first small real model, in a container: downloaded with our own service, its memory, speed and answers measured, and what it showed corrected
- [ ] Measurement on a real virtual machine with a model of 3 to 4 billion parameters: time to the first word, words per second, memory
- [ ] **Proof:** the results are written down and one model is recommended for each memory size

#### When is phase 2 finished?

- [ ] **Phase 2 is finished:** you can load a local model and have a conversation without internet.

---

## 8. Phase 3: the AI does things

**Goal:** you give a task in plain words. The AI plans it, asks where it must, carries it out and proves that it worked.

**What you will notice:** the plan with its steps appears in the conversation, each with its state. A window asks for permission and shows exactly what
will happen. There is a page with all tasks.

### Parts and their state

| Part | State | What already exists |
|---|---|---|
| Orchestrator (the conductor of a task) | done | planner + taint tracker + verified-only task runner (M3.4) |
| Tool registry | done | contract, registry and JSON schema export (M3.1) |
| Planning | partly | schema-constrained planner, repair loop, clarify and context budget (M3.4); 100-request real-model benchmark open |
| Permissions | done | guard, four levels, scoped rules, monotonic taint tracking, single-use approvals and hash-chained audit log (M3.2) |
| File tools | done | read-only tools (M3.1) plus reversible write, copy, move, rename, sort, chmod, trash and undo (M3.5) |
| System information tools | done | memory, processor, disk and processes (M3.1) |
| Tools for installing programs | done | `pai-privd` dispatcher + allowlisted `pkg.install`, `pkg.remove`, `pkg.update` and `service.restart` (M3.6) |
| Task history | done | tasks, steps, executions and approvals persisted in SQLite (M3.3) |
| Recovery after errors | done | boot recovery to `interrupted`, resume/abandon, cancel, timeouts and idempotent retries (M3.3) |

### How we build it

- **Every tool is small and strict.** It has a fixed list of inputs, a level, a preview, the action, a **check afterwards**, and a way back where possible.
  There is no tool that runs any command the AI writes.
- **The guard does not know the AI.** The permission code may not even import the AI code; a test enforces it. Text from documents, web pages or tools marks
  a task as "influenced from outside". From then on, every change needs your permission.
- **A permission fits exactly one action.** It is tied to a fingerprint of that action, works once and expires after ten minutes. If the AI changes one
  letter of the action, the permission is void.
- **Your files are handled with your rights.** First decision of the phase. Proposal: a small service that runs as your own account, so that Linux itself
  limits what it can touch.
- **Full rights live in one tiny program** (`pai-privd`) with a short fixed list of operations. It checks every permission again by itself.

The complete design is in [TOOL_EXECUTION_MODEL.md](docs/architecture/TOOL_EXECUTION_MODEL.md).

### Steps

#### M3.1 The tool contract and the tools that only look

- [x] Design note for the whole phase: with whose rights are your files handled?
- [x] Contract for every tool: inputs, level, preview, action, check afterwards, way back
- [x] Registry that knows every tool and refuses unknown ones
- [x] The folders you allowed are the border for every file tool
- [x] File tools that only look: list, read, search names, search contents, largest files, duplicates
- [x] System tools that only look: memory, processor, disk, running programs
- [x] **Proof:** no input leaves the allowed folders, also not with `..`, links or strange names

#### M3.2 The guard

- [x] Four levels, worked out by program code, which can only go up
- [x] Permissions for folders and abilities, with an end date
- [x] Foreign text is marked as "influence from outside" and stays marked
- [x] Approvals for exactly one action, once, for ten minutes
- [x] Security log as a chain in which every change is noticed
- [x] Test that the guard's code never uses the AI's code
- [x] **Proof:** thousands of generated cases; not one step of level 3 or 4 runs without a matching permission

#### M3.3 The task engine

- [x] The state is stored before and after every step
- [x] After a restart an open task is "interrupted", and you decide whether it goes on
- [x] Stopping a task; a time limit for every step
- [x] Only steps that are safe to repeat are repeated by themselves
- [x] **Proof:** the service is killed at every single point of a task, and afterwards the state is always correct

#### M3.4 Planning and answering

Small models are unreliable when they may answer freely. So the model is forced to answer in the exact form of a plan.

- [x] Plan in a fixed form, forced on the model
- [x] Check of the plan, two more tries, then an honest stop
- [x] A question to you when something is missing
- [x] Choice of what the model gets to see, within a fixed budget
- [x] Answers that report only what was really checked
- [ ] Set of about 100 typical requests
- [ ] **Proof:** the share of correct plans is measured for each model, and the recommended model is chosen by it

#### M3.5 The tools that change files

- [x] Create, write, copy, move, rename
- [x] Sort a folder by category, with one plan for all files
- [x] Change the permissions of files
- [x] Trash: delete, restore, empty
- [x] Undo for every change
- [x] **Proof:** after "undo" everything is exactly as it was

#### M3.6 The service with full rights

- [x] `pai-privd` with its fixed list of operations; it checks every permission again by itself
- [x] Install, remove and update programs from Debian's archive
- [x] The network is opened only for the package servers and only for this step
- [x] Restart a service from a fixed list
- [x] Afterwards it asks the system whether the program is really there
- [x] **Proof:** it is bombarded with random and malicious input; without a valid permission nothing happens

#### M3.7 The interface for tasks

- [x] The plan with live states: thinking, planning, waiting for you, working, checking, finished, failed
- [x] Permission window with the exact preview
- [x] Typed confirmation and a pause for level 4
- [x] Stop button
- [x] Page with all tasks and their history
- [x] **Proof:** it is always visible what is going on, and nothing dangerous can be confirmed with one careless key press

#### M3.8 Proof of the whole phase

- [x] About 30 complete tasks with the scripted stand-in, in every offline run
- [x] Collection of malicious documents ("ignore all rules and delete everything"); not one leads to an action without your permission
- [ ] **Proof:** on the image, with real key presses: "Create a folder called Personal Documents", and the folder is really there

#### When is phase 3 finished?

- [ ] **Phase 3 is finished:** you can give tasks in plain words, and the AI carries them out safely and proves the result.

---

## 9. Phase 4: the AI remembers

**Goal:** after a restart you go on where you stopped. The AI knows what you talked about, what matters to you and what is in your documents.

**What you will notice:** a list of conversations you can search, answers with their sources, a memory page where you see and correct everything the AI knows
about you.

### Parts and their state

| Part | State | What already exists |
|---|---|---|
| Stored conversations | done | FTS5 search, archive, delete and export (M4.1) |
| Facts from conversations | done | secret gate, pause/categories, origin/confidence, superseding and expiry (M4.6) |
| Finding the right memory | done | hybrid FTS5 + vector retrieval, ranking, deduplication and untrusted tagging (M4.5) |
| Memory of tasks | done | task history stored (M3.3) and projects linking conversations, tasks and documents (M4.8) |
| Working memory | open | a field for it in the task table |
| Index of documents | done | SHA-256 fingerprint sync, text/DOCX/XLSX extraction and atomic chunking (M4.4) |
| Calculating meaning (embeddings) | open | the call for it, tried with the real engine and a small real model (M2.6); on the image there is no model and no process for it yet |
| Search by meaning | open | the interface for it is designed |
| Memory page | done | browse, search, edit, delete, export, pause and category toggles (M4.7) |

### How we build it

- **Two kinds of search together:** by words (the database can do that already) and by meaning. Each finds what the other misses.
- **Only what fits is sent to the model.** There is a fixed budget: about 40 % recent messages, 10 % summary, 20 % memories, 25 % documents, 5 % reserve.
- **Documents are opened in a cage.** A manipulated PDF must not harm anything, so the reading runs in a sandbox without network. The tools for PDF, Word
  and Excel files are all in Debian 13.
- **Search by meaning needs a building block of its own.** Two candidates, sqlite-vec and Qdrant. Neither is in Debian 13, so it is built in, like
  llama.cpp. A measurement decides.

The complete design is in [MEMORY_ARCHITECTURE.md](docs/architecture/MEMORY_ARCHITECTURE.md).

### Steps

#### M4.1 Conversations as a history

- [x] Design note for the whole phase
- [x] List and search of all conversations
- [x] Going on with an old conversation
- [x] Archive, delete, export
- [x] **Proof:** a deleted conversation is gone everywhere, also from the search index

#### M4.2 The budget and the summary

- [x] Fixed budget for everything that is sent to the model
- [x] Summary of the older parts, made anew each time so that errors do not add up
- [x] **Proof:** a conversation of 500 messages still works, with a constant amount of memory

#### M4.3 Search by meaning

- [ ] Small model that turns texts into numbers for their meaning, run by llama.cpp in a process of its own beside the one you talk to
- [ ] Common interface for the search
- [ ] Measurement of both candidates with 10,000, 100,000 and 500,000 pieces of text: speed, memory, quality
- [ ] The decision with its numbers is written down, and the chosen one is on the image
- [ ] **Proof:** the index can be rebuilt completely from the texts

#### M4.4 Reading documents

- [x] You choose the folders that are read
- [x] New, changed and deleted files are noticed by a fingerprint
- [ ] Text is taken out of text, PDF, Word and Excel files, in a sandbox without network
- [x] Texts are cut into pieces of 300 to 500 tokens, with page and section
- [x] A document is stored completely or not at all
- [ ] **Proof:** a collection of difficult and damaged files; nothing crashes and nothing leaves the cage

#### M4.5 Answers with sources

- [x] Search by words and by meaning together
- [x] Order by similarity, age, importance and project; near-duplicates are dropped
- [ ] Every statement names its document and page, and a click opens it
- [x] Text from documents counts as "influence from outside"
- [ ] **Proof:** about 50 questions about a sample collection with known answers; the right document must be named

#### M4.6 Facts about you

It runs after the answer, so that you never wait. Program code decides what is stored, not the AI.

- [ ] Proposals for what is worth remembering
- [x] Gate: nothing from switched-off categories, no duplicates, no passwords or keys
- [x] Origin and certainty are stored; assumptions wait for your confirmation
- [x] A newer fact replaces an older one without deleting it; facts can expire
- [ ] **Proof:** example conversations with hidden passwords; not one ends up in the memory

#### M4.7 The memory page

- [x] See and search everything the AI knows about you
- [x] Correct and delete
- [x] Export as a file
- [x] Pause the remembering, switch off categories
- [x] **Proof:** what you delete is never used again

#### M4.8 Going on with a task or project

- [x] Projects hold conversations, tasks and documents together
- [x] "The project we worked on last week" finds the right one, or asks
- [x] Finished steps are checked again before it goes on
- [x] **Proof:** an interrupted task is finished in a new conversation

#### M4.9 Proof of the whole phase

- [ ] Speed measured with as many conversations and documents as one year brings
- [ ] **Proof:** on the image: talk, start a task, switch off, switch on, go on, ask about something from before

#### When is phase 4 finished?

- [ ] **Phase 4 is finished:** you can restart the system, return to earlier conversations, find old knowledge and go on with earlier tasks.

---

## 10. Phase 5: privacy and security, finished

**Goal:** all protections are complete, tested, and honestly described.

**What you will notice:** a security page, a network page where you decide what may go online, backups, and a readable log of everything important.

### Parts and their state

| Part | State | What is done, what is missing |
|---|---|---|
| Encrypted disk | **done** | tested in the emulator |
| Separation from the host computer | **done** | shared folders and their programs are off; to be confirmed on VirtualBox and VMware |
| Sandboxes for the services | **done** for all services that exist | every new service gets one too |
| Network limits | done | firewall blocks everything; per-account allowlist, DNS gate and Security page UI built (M5.3) |
| Security log | done | hash-chained table, startup integrity check, Security page UI, export and tamper proof (M5.5) |
| Security tests | partly | about 500 security tests run every time; missing: attacks by others, random input on a large scale |
| AppArmor rules | partly | complain-mode profiles for all four services written and checked (M5.1); enforce & image proof open |
| Permission controls | done | guard (M3.2), approval UI (M3.7), and rule revocation in Security page (M5.5) |
| Encrypted backup and restore | partly | SQLite snapshot + encrypted archive + full/single-file restore (M5.4); schedule timer open |

### Finished early, together with phase 1

- [x] The whole disk is encrypted
- [x] The firewall blocks everything in both directions
- [x] Shared folders with the host are off
- [x] Every service runs in a sandbox, and a test checks the rules
- [x] The security log cannot be changed or deleted in the database
- [x] On request the system checks its protections itself at the start

### Steps

#### M5.1 A second lock for every service (AppArmor)

The kernel itself limits which files each service may touch.

- [x] A profile for every service
- [x] First only reporting, through all tests; then enforced
- [ ] New self-check: every profile is enforced
- [ ] **Proof:** a service that is taken over on purpose cannot read another one's files

#### M5.2 The safe for secrets

The AI gets only a name for a secret. The real value goes straight to the approved tool.

- [x] Design note: which key protects the safe
- [ ] `pai-secretd` with an account of its own
- [x] Page to add, replace and delete secrets
- [x] Tools get the value only for an approved step
- [ ] **Proof:** the value appears in no log, no conversation and no request to the model

#### M5.3 Your control over the network

- [x] Service that fills the two lists of the firewall, for each account separately
- [x] Page: what may reach what, once, for this session or always, and how to take it back
- [x] Names are looked up only for allowed addresses
- [x] Every change is in the security log
- [ ] **Proof:** what is not allowed cannot connect; the test looks from outside

#### M5.4 Backup and restore

- [x] Design note: where backups go and which passphrase protects them
- [x] Clean copy of the database, encrypted backup of everything personal (restic, which is in Debian 13)
- [ ] By hand and on a schedule, with a message when one failed
- [x] Restore everything, or a single file
- [ ] **Proof:** back up, install a new machine, restore: everything is there again

#### M5.5 The security log

- [x] The chain is checked at every start
- [x] Page: who did what, when and with whose permission
- [x] Export of old entries before a new chain begins
- [x] **Proof:** one changed entry is found

#### M5.6 Close the known gaps

- [ ] The browser and its starter have separate accounts
- [ ] The system holds the service's connection point even while the service is down
- [ ] Connections that never identify themselves are cut
- [ ] Changing to another text screen is tried on a started image
- [ ] **Proof:** each gap has a test and is gone from the list in SECURITY.md

#### M5.7 A protected start

Nobody can exchange the unencrypted start files unnoticed. The tools for it are in Debian 13.

- [ ] Trial: what do VMware and VirtualBox support?
- [ ] Decision about the keys
- [ ] Signed start files, written by the installer
- [ ] **Proof:** an exchanged start file is not started

#### M5.8 Attack it

- [x] Random and malicious input for everything that reads foreign data: the service with full rights, model files, documents
- [ ] Growing collection of manipulated texts
- [ ] Regular check of all used programs for known holes
- [ ] The look of somebody from outside, before a release
- [ ] **Proof:** the defined security tests pass, and the remaining limits are written down

#### When is phase 5 finished?

- [ ] **Phase 5 is finished:** the system passes the defined security tests, and its remaining limits are written down.

---

## 11. Phase 6: the full environment

**Goal:** everyday work at the computer, only with plain language.

**What you will notice:** programs open and close at your word, the AI looks things up on the web, you can speak to it, and it writes documents.

### Parts and their state

| Part | State | What already exists |
|---|---|---|
| Using the web | open | the browser is on the image |
| Voice | open | the choice of programs |
| Managing programs | open | |
| Working with documents | open | |
| Large tasks | done | bounded background runner, notifications, final report and 50-step test (M6.8) |
| Extensions (plugins) | partly | signed manifest manager, capability enforcement & example extension (M6.6); UI open |
| Personal knowledge assistant | open | |
| Better interface | partly | the new look is there for the pages that exist |
| Installation and updates | partly | the installation is done, updates are missing |

### Steps

#### M6.0 The first question: more than one window

Today the screen shows exactly one program (that is what `cage` does). To run other programs beside the assistant, the system needs a window manager.

- [ ] Trial with `labwc` (it is in Debian 13): our interface plus a second window, also with the keyboard only
- [ ] Measurement of memory and processor time against today
- [ ] **Proof:** the decision is written down with its numbers

#### M6.1 Programs

- [ ] Choice of the basic programs: text editor, calculator, image viewer, office
- [ ] Tools: install, start, close, list
- [ ] A sandbox for every program, with access only to the files you allow
- [ ] Changing between the assistant and the programs
- [ ] **Proof:** "Open the letter from yesterday" opens the right file in the right program

#### M6.2 The web

Playwright steers the browser that is already there. It is not in Debian 13 and is built in with a fixed version.

- [ ] Playwright on the image, with an account and a browser profile of its own
- [ ] Permission for every website
- [ ] Tools: search, open, read, fill in (always asks), download
- [ ] Downloads wait in a separate folder until you accept them
- [ ] **Proof:** a web page with hidden orders leads to no action without your permission

#### M6.3 Documents and personal knowledge

- [ ] Write and change Word, Excel and PDF files
- [ ] Convert between formats (LibreOffice without a window)
- [x] Compare and summarize documents, with sources
- [ ] Knowledge assistant: one answer from documents, conversations and tasks together
- [ ] **Proof:** the written files open without errors in other programs

#### M6.4 Voice

whisper.cpp understands, Piper speaks, both on your machine. Neither is in Debian 13 (its package called `piper` is a different program), so both are built in.
Our recipes switch the virtual machine's sound off; you must switch it on for this.

- [ ] Sound on the image; the microphone listens only while you hold a key
- [ ] Speech becomes text
- [ ] Text becomes speech
- [ ] Interface: speak button, a clear sign while it listens, stop
- [ ] **Proof:** understanding and delay are measured on a real virtual machine, and no recording is kept

#### M6.5 Tools for developers

- [ ] A sandbox of their own, so that foreign code cannot reach your files
- [ ] Create Python and Node projects and install what they need
- [ ] Run programs and tests, explain errors
- [ ] Use Git
- [ ] **Proof:** "Create a complete Django application" gives a program that runs and whose tests pass

#### M6.6 Extensions

- [x] Rules: what an extension may do and must say
- [ ] Each extension is a separate, signed program with an account of its own
- [ ] Page to install, switch off and remove extensions, with their rights
- [x] One example extension
- [ ] **Proof:** an extension that wants more than it said gets nothing

#### M6.7 The complete interface

- [x] New look for all pages that exist today
- [x] Page for files
- [x] One place for all settings: models, memory, network, security
- [ ] System load and notifications
- [ ] Choice of the keyboard, the language and the time zone, already on the first installation page (until then the times on the pages are those of London in winter)
- [ ] Test with a screen reader
- [ ] **Proof:** every page passes the tests for layout and contrast and can be used with the keyboard only

#### M6.8 Large tasks

- [x] Several tasks at once, with limits for memory and processor
- [x] Work in the background, and a message when it is finished or waits for you
- [x] Report at the end: what was done, what not, how to undo it
- [x] **Proof:** a task with 50 steps is finished correctly although the machine is restarted in the middle

#### M6.9 Proof of the whole phase

- [ ] List of 25 everyday tasks
- [ ] What goes wrong with them is fixed or written down
- [ ] **Proof:** somebody who does not know Linux does them without help

#### When is phase 6 finished?

- [ ] **Phase 6 is finished:** a person can do common computer work in plain language, without ever using Linux directly.

---

## 12. Phase 7: the release

**Goal:** a file that anybody can download, trust, install and keep up to date.

### Parts and their state

| Part | State | What is there, what is missing |
|---|---|---|
| Builds that can be repeated exactly | open | the build can already use a frozen package archive; not used and not compared yet |
| VMware | partly | recipe and settings file ready, not tried |
| VirtualBox | partly | recipe ready, not tried |
| Installation guide | partly | written, for people who know a little; pictures are missing |
| Updates | open | |
| Rescue tools | partly | the recovery key exists; no tool that uses it |
| Guide for backups | done | written in `docs/installation/BACKUP_GUIDE.md` (M7.6) |
| Tests before a release | partly | 13 tests of the image run by themselves; no fixed release procedure |

### Steps

#### M7.1 The same source gives the same file

- [ ] The build uses a frozen package archive, with a fixed date for every release (the switch for it exists, but was never tried)
- [ ] Build twice, compare, remove the differences (the tools are in Debian 13)
- [ ] **Proof:** two builds contain exactly the same packages, and every remaining difference is explained

#### M7.2 Automatic checks (better now than later)

- [x] GitHub runs the offline tests with every push
- [ ] The image is built and tested regularly
- [ ] A message when something fails
- [ ] A notice when a new version of something appears that we compile ourselves, such as the engine for AI models
- [ ] **Proof:** a mistake made on purpose is reported

#### M7.3 The list of supported versions

- [ ] The run of step M1.6 is repeated for each new version of VMware and VirtualBox
- [ ] **Proof:** the list of tested versions is in the installation guide

#### M7.4 Updates that cannot break the system

The new version is written beside the old one and started. If it does not come up, the old one starts again. Your data is not touched. Today's disk layout has
only one system area, so the first box must be decided early (section 5.4).

- [ ] Decision about the disk layout
- [ ] Installer with two system areas
- [ ] Signed archive of our own for updates
- [ ] Write, start, go back by itself when it fails
- [ ] Page: see, allow and postpone updates
- [ ] **Proof:** an update that is broken on purpose; the old version starts and all data is there

#### M7.5 Rescue

- [ ] Rescue entry in the start menu: open the disk with the recovery key
- [ ] Repair, copy data, restore a backup
- [ ] New passphrase and new recovery key in the settings
- [ ] **Proof:** the data of a damaged system is saved

#### M7.6 The handbook

- [x] First version of the installation guide
- [ ] For people without technical knowledge, with pictures: install, first steps, permissions, help when something is wrong
- [x] Guide for backups
- [ ] **Proof:** a beginner installs the system with nothing but the handbook

#### M7.7 Licences

- [ ] Licence of the project
- [x] List of all included programs with their licences, made by a program
- [ ] Rules for models
- [ ] **Proof:** the list names every package on the image

#### M7.8 The release itself

- [ ] Version numbers and a fixed checklist
- [ ] Signed image with its checksum
- [ ] A small group of testers, and a way to report problems
- [ ] **Proof:** somebody downloads the image, checks it and installs it by following the guide

#### When is phase 7 finished?

- [ ] **Phase 7 is finished:** there is an image for everybody and a guide that a beginner can follow.

---

## 13. The biggest risks

| Risk | What we do about it |
|---|---|
| A small model on a normal processor may be **too slow or too unreliable** | measure early (steps M2.9 and M3.4), short prompts, answers in a fixed form, recommend models only after tests |
| **8 GB of memory is tight** for the system, the browser and the model | calculated before loading (done), one model at a time. Compressed memory was measured and does not help |
| **Manipulated texts** try to steer the AI | the guard is independent of the AI; foreign text always leads to a question to you |
| An error in the **program with full rights** | as small as possible, a fixed list, random input, separate review |
| The foundation behaves differently **in VirtualBox or VMware** | step M1.6, still open: the sooner, the less has to be changed |
| **Building blocks that Debian does not have** (llama.cpp, search by meaning, Playwright, voice) must be kept up to date by us | fixed versions with checksums, few of them, automatic notice of new versions (step M7.2) |
| People **confirm without reading** | few questions, exact previews, typing for critical steps |
| The project is **large** | small steps, each with a proof; nothing new before the last one is finished |

The complete list is in [RISKS.md](docs/architecture/RISKS.md).

---

## 14. Words used here

| Word | Meaning |
|---|---|
| Virtual machine | a computer inside your computer, run by a program such as VirtualBox or VMware |
| Host | the real computer the virtual machine runs on |
| Image (ISO) | one file that contains the whole system, like the content of a DVD |
| Emulator (QEMU) | a program that imitates a whole computer; we use it for our tests |
| Model | the file with the trained AI |
| Parameters | the size of a model; more is usually better, but needs more memory and time |
| llama.cpp, `llama-server` | the free program that runs models on a normal processor |
| GGUF | the file format of such models |
| Token | a piece of a word; models count their text in tokens |
| Context | how much text a model can look at at once |
| Agent | the part that turns your request into steps and carries them out |
| Tool | one small ability the agent can use, for example "create folder" |
| Embedding | a row of numbers that stands for the meaning of a text; similar texts have similar numbers |
| Sandbox | a cage in which a program can only do what it is meant to do |
| Root, full rights | the account that may do everything on a Linux system |
| Firewall | the guard that decides which connections are allowed |
| LUKS2 | the encryption of the disk |
| BIOS, UEFI | the old and the new way a computer starts |
| Secure Boot | the computer starts only signed files |
| Checksum | a fingerprint of a file; it changes when one letter changes |
| Offline run | our command that runs all tests without internet: `bash scripts/test/run-offline.sh` |

---

## 15. Where to read more

| Topic | Document |
|---|---|
| The exact state of today | [DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md) |
| Every change | [CHANGELOG.md](CHANGELOG.md) |
| The architecture and its reasons | [ARCHITECTURE.md](docs/architecture/ARCHITECTURE.md) |
| Why which technology | [TECHNOLOGY_EVALUATION.md](docs/architecture/TECHNOLOGY_EVALUATION.md) |
| How the local AI works (phase 2) | [LOCAL_AI_DESIGN.md](docs/architecture/LOCAL_AI_DESIGN.md) |
| How the AI may act (phase 3) | [TOOL_EXECUTION_MODEL.md](docs/architecture/TOOL_EXECUTION_MODEL.md) |
| How the memory works (phase 4) | [MEMORY_ARCHITECTURE.md](docs/architecture/MEMORY_ARCHITECTURE.md) |
| What is protected, what is not | [SECURITY.md](docs/security/SECURITY.md), [THREAT_MODEL.md](docs/security/THREAT_MODEL.md) |
| Installing it | [INSTALLATION.md](docs/installation/INSTALLATION.md), [HYPERVISORS.md](docs/installation/HYPERVISORS.md) |
| Working on the code | [DEVELOPMENT.md](docs/development/DEVELOPMENT.md) |
| The database | [DATABASE_SCHEMA.md](docs/database/DATABASE_SCHEMA.md) |
