# Local AI design (phase 2)

Status: design note of 25 December 2026, written before the first step of the phase. What is built and tested is in
[section 9](#9-what-is-built-and-how-it-was-tested); everything else is the plan for the rest of phase 2 in [PROJECT_PLAN](../../PROJECT_PLAN.md).

Goal of the phase: a person loads a model and has a conversation with it, without internet.

## 1. The decisions

| # | Decision | Why | Considered instead |
|---|---|---|---|
| 1 | The engine is **llama.cpp 1.2.0**, and of it only `llama-server`, compiled from source while the image is built | It runs on a plain processor and reads the common model files. Debian 13 does not have it; 1.2.0 is its newest stable release (16 December 2026), and Debian's own developers have packaged it too, so far only in their development version | The project's ready-made programs (built elsewhere, with every feature), its daily builds (about 25 a day, untested), Ollama (a second service with its own store) |
| 2 | **The engine manages models itself** (its "router"): it lists, measures, loads and unloads them on request | It exists and is maintained. A manager of our own would be a second program that starts and watches processes | Our own manager. Its one advantage, an engine compiled without the ability to start programs, is reached by decision 6 |
| 3 | **One service, `pai-llm`**, with an account of its own; it always runs and waits, with no model loaded | The interface can always ask what is there. Waiting costs no measurable processor time and about 6 MB of memory | Starting it on demand: one more thing that can fail when somebody wants an answer |
| 4 | **A private connection**: the Unix socket `/run/pai-llm/engine.sock`, open only to the backend and to the self-check | Nothing else can talk to a model, not even the browser | A network port on this computer: every program could connect to it |
| 5 | **No network at all.** The service lives in a network of its own that contains nothing but itself | Whatever a manipulated model file manages to do, it cannot send anything. The firewall is not even needed for this | A firewall rule for the account: one mistake in the rules would open it |
| 6 | **It can start nothing but itself** (`NoExecPaths=`) | The engine contains tools that run commands for an AI. They are switched off; this makes sure they could not run even if somebody switched them on | Trusting the switch |
| 7 | **Models lie in `/var/lib/pai-models`** and belong to an account of their own, `pai-models` (decision 10). The engine and the backend can only read them | A taken-over engine cannot replace a model | The backend's folder: it is closed to every other account, and has to stay so |
| 8 | **One model at a time**, loaded only when the backend says so | 8 GB of memory | Loading whatever a request names |
| 9 | **The engine keeps nothing**: no conversation in the system's log, and nothing at all on the disk | Conversations belong in our database, where the person can see and delete them | |
| 10 | **The store is kept by a small service without any special rights** (`pai-models`): it may read disc drives and write into the folder of the models, and nothing else | The plan expected a helper with full rights. None are needed, so a mistake in it cannot cost more than the models | A helper that runs as root |
| 11 | **A model comes in on a disc image** (a CD, ISO 9660), and we read the disc ourselves | Every hypervisor can insert one while the machine runs. The file system on a strange disc is read by a small program without rights, and never by the kernel, where a hole would mean control of everything | Mounting the disc. Hard disks and USB sticks: reading them needs full rights, or the right to read every disk, our own included |

## 2. The parts

```
 pai-ui          the window (browser)
    │  HTTP inside this computer, with a session
 pai             the backend: conversations, models, permissions
    │  /run/pai-llm/engine.sock                        only the group pai-llm: the backend (and the self-check)
 pai-llm         llama-server, the router: lists, measures, loads, unloads
    │  a port in a network that only the two of them share
 pai-llm         llama-server, the loaded model: one process, ended when the model is unloaded

 /var/lib/pai-models   pai-models owns it, the group pai-llm may read it
```

The two boxes named `pai-llm` are the same program and the same locked-in service. If the lower one crashes (a damaged model, too little memory), the upper one
notices and the backend can say so.

## 3. How the engine is built

In a stage of its own in [`os/build/Dockerfile`](../../os/build/Dockerfile), so that Docker repeats it only when the recipe changes.

- **The source is fixed** by its version and its SHA-256. A changed archive stops the build.
- **Compiling has no network.** By default llama.cpp would download a ready-made web page while it is being built; that is off as well.
- **Left out:** the web page, encryption for network connections (nothing connects), the tools, examples and tests. Compiled with Debian's hardening options,
  because the engine reads files that come from strangers. The build looks for two of these checks in the finished program and stops when they are missing.
- **Every processor gets its own instructions.** The calculating part is built for 14 generations of x86 processors, from the first 64-bit ones to the newest. The
  engine tries them when it starts and takes the best one that runs. So an image built on a new computer also starts on an old one.
- On the image it lies in `/usr/lib/pai/llama`, with its licence and those of the code of others in it. While the image is built, it is started once inside it, so a missing library of the system is found there; that a model can
  be loaded is shown by the test of the finished image.

## 4. How it is started

```
llama-server --host /run/pai-llm/engine.sock --models-dir /var/lib/pai-models --models-max 1 --no-models-autoload --offline --no-ui ...
```

The complete line, with a reason for every option, is in the unit file [`pai-llm.service`](../../os/llm/rootfs/etc/systemd/system/pai-llm.service). The engine can also be configured
by files and environment variables. The unit sets neither, and the places it looks in belong to root.

## 5. The cage

The unit fulfils the same rules as every service of the image (`tests/security/test_systemd_units.py`). Beyond them:

- `PrivateNetwork=yes`: decision 5.
- `NoExecPaths=`, and `ExecPaths=` with the engine and the five libraries of the system it is made with: decision 6. There is no shell and no Python for it, and it cannot
  start a program that it brought along, not even one that exists only in memory: the kernel does not answer the call for that.
- **It sees only what it needs.** `/run` and `/var` are empty for it but for its connection and the models. There lie the data of the other services, and also their
  connections. "No network" does not cover these: one of them looks up internet names for anybody who asks, and that would be a way out.
  What it can still read is what every program may read: the general files of the system (`/etc`, `/usr`), which hold no secret.
- **It can write nothing.** Not a byte into any file, so it cannot fill the folder of its connection either. It shares no memory with other programs, and has no key ring,
  which would outlive the service.
- **Its log is filtered.** Only lines that say why a model could not be loaded, or the service not started, get into the system's log. Other messages of the engine can
  quote what a person asked: a question that it cannot read (half a character from a foreign file name is enough) is repeated in full in the message about it.
- **What remains is the kernel.** A hole in it would be a way out. Two parts of it that are known from attacks of this kind, and that the engine does not need, are closed
  (`io_uring`, `userfaultfd`).
- A limit for its memory, so that the rest of the system keeps some; and if memory runs out all the same, the process of the model is ended first, not the
  window, and the engine goes on.
- One deviation from the rules, with its reason in the unit: files it creates may be used by its group, because the only file it creates is the connection.

## 6. Accounts and folders

| Account | May | May not |
|---|---|---|
| `pai-llm` (engine) | read models, answer on its connection | reach any network, start other programs, write models, read anything of the backend |
| `pai` (backend) | talk to the engine, read the models, ask the store to bring one in or delete it | change models |
| `pai-models` (store) | read disc drives, take finished downloads, write the folder of the models | reach any network, read anything of the other services, any other disk |
| `pai-selfcheck` (only when a self-check runs) | talk to the engine, read the models | change models |
| `pai-ui` (window) | talk to the backend | talk to the engine, see the models |
| `pai-download` | ask huggingface.co and write into its waiting folder, while the firewall lets it out | reach anything else, read or write the models, read anything of the other services |

## 7. How the next steps use this

- **M2.2, does it fit?** Built: `model_runtime/manager`, described in section 9. Everything below can ask it, also about a file that is not among the models yet.
- **M2.3, bring a model, and M2.4, download one.** Built, described in section 9.
- **M2.5, load and switch, and M2.7, the conversation.** Built, described in section 9. Worth knowing for whoever goes on: for the models it has, the engine gives numbers of its own
  (`memory` in `GET /models`). Where its weights or its conversation are larger than ours, the file is of a kind that our calculation does not know yet, and the engine is right. (Its working
  memory it counts 250 to 540 MB too high: with an answer for each of 512 tokens, of which it only ever makes one.) Looking for new files (`/models?reload=1`) wipes the note about a failed
  load, so read that first.
- **M2.6, any model.** Built, described in section 9: `ModelProvider` (`backend/llm/provider.py`), the adapter for this engine (`model_runtime/adapters`), and what a model is able to do.
  Phase 3 asks for its plans with `answer(..., form=...)`. Phase 4 needs an engine of its own for `embed`, beside the one people talk to.
- **M2.8, who is asking.** Independent of the engine.
- **M2.9, proof.** The image, the toy model on a second disc, no network card.

## 8. The toy model

`model_runtime/tests/toy_model.py` writes a real model file of 2 MB whose answer is always the same sentence. Its weights are not trained but set. The engine treats it like any other model. So a test can
check an answer word for word, nothing has to be downloaded, and no licence is involved. It says nothing about quality or speed; that needs real models (M2.9).

## 9. What is built, and how it was tested

### The engine in its cage (M2.1)

The engine in the image build, the service with its cage, the folder for models, the membership in the group `pai-llm`, three
self-checks and the toy model. Nothing uses the engine yet: the interface still says that the assistant is not available.

| Test | What it showed |
|---|---|
| `bash model_runtime/tests/integration/run.sh`: the real engine in the real service, under Debian's systemd in a container. 129 checks, about a minute | The service starts in its cage and answers the backend and the self-check; the window's account is refused. The toy model is found, measured before it is loaded, loaded, and answers word for word, in one piece and word by word. Nothing of what is asked gets into the log, also when the engine cannot read it, and no file is left behind. Four kinds of damaged files are refused; the engine and the log say so. If the model's process dies or needs too much memory, the engine goes on; if the engine itself dies, it comes back by itself |
| The same run, with a stranger's program in the engine's place ([`intruder.py`](../../model_runtime/tests/integration/intruder.py)), as if a manipulated model file had taken it over | It tries 32 ways out: the network and the connections of others, starting programs in five ways, the data of others, changing a model, leaving something behind, the kernel itself. **Inside the cage none of them works. Without the cage all of them do** (but for one that this computer does not offer to anybody), so each of them is a real attack |
| The same run, with the engine's own tools for running commands switched on by purpose | No command can be started. Without the lock it can |
| The same run on an imitated processor of 2006 | The engine takes another calculating part than on today's processor, and gives the same answer |
| The same run with one lock taken away, for each of 29 locks | It notices every one |
| The offline run | The recipe, every option, the folders and the accounts are as written here. 74 mistakes made on purpose in them and in the self-check were all noticed |
| The finished image in the emulator: its self-check | 19 of 19 on the image, 21 of 21 on the system it installed. Three of the checks are about the engine: it answers, it is in a network of its own, it has no special rights |
| The finished image with the toy model, `tests/end_to_end/test_engine_iso.py`: once on everything the emulator can imitate, once on a processor of 2006 | The model is loaded and answers word for word on both. The process of the model sees its connection and the models, and nothing of the other services. From the network of the engine and of the model nothing can be reached, not even the machine's own address, which the machine itself does reach. Neither question is in the log |

**Not tested** in this step: a real model ([later](#a-real-model-m29-begun) one ran); VirtualBox, VMware and real hardware; the parts for processors that neither this
computer nor the emulator has.

**Things that cost us a hole each**, for whoever changes the service or the recipe. The tests above show all of them:

- `NoExecPaths=/` leaves out every place that gets a mount of its own, so a program could be started from `/tmp` until that was named as well.
- A folder in `TemporaryFileSystem=` that is also named in `NoExecPaths=` is silently *not* replaced by an empty one.
- No list of folders keeps a program from being started out of memory (`memfd_create`), and none hides the old kind of shared memory, which has no path.
- The library folder of the image has programs in it. In a small container it has none, so a test there finds nothing wrong.
- cmake does not know `CPPFLAGS`. Two of the hardening options were lost that way, and nothing said so.

What the next steps should know: the engine leaves its connection file behind when it ends and does not start while an old one is there (the service removes it); it
measures a model with a short-lived process of its own, so for a moment there can be two; and its default settings are made for large computers (8 GB of memory for earlier
questions, the longest conversation the model can have).

### Does a model fit? (M2.2)

`python3 -m model_runtime.manager <model file>` answers in words, for example:

> Llama 3.2 3B fits: it needs 2.9 GiB of memory, and 5.2 GiB are free. With a conversation of up to 18,400 words it fits well.

**Four parts.** `model_file.py` reads the head of the file without trusting it. `model_build.py` knows what the engine makes of what it says, for every kind of model. `machine.py` reads what the
computer has, only from `/sys`: `/proc/meminfo` is hidden from the backend on purpose. `fit.py` calculates:

| What takes memory | How much |
|---|---|
| The weights | As much as in the file. The first table can count twice: some models use it again as the last one, and in some packings the engine then keeps a second, sorted copy |
| The conversation | For each token (a word or a part of one) and each layer: 2 numbers for each head and its size, with 2 bytes each. Some kinds remember only the last part of the conversation in most layers, others keep a state of fixed size there |
| Copies of it | Two copies of whatever cannot be undone: the last part, and the states |
| Working memory | For 128 tokens at once: 4 bytes × (3 × the inner width + 5 × the width), and 2 bytes for each token of the conversation. A few kinds have their width several times, side by side, and a few write down who sees whom, for each head, which is far more |
| The engine and the dictionary | 80 MiB, of which about half is a reserve, and 192 bytes for each entry |

"Fits" means that 512 MiB stay free after that; "tight" that it works, but less stays free; "too large" that the engine would be ended while loading.

**The one rule for whoever changes this:** what a file says may make the result smaller only for kinds of models of which we know that the engine follows it there. A file can say that its layers remember
only the last part of the conversation, and the engine remembers everything all the same. Where we do not know, the larger number counts. (A file made to deceive can still make the engine
take more than we say. Then the limit of its service ends it.)

**Known models**, with room for a conversation of 8192 tokens: about 6,000 words, or a dozen pages. "We say" is the calculation; "used" is what the real service really held after a conversation that filled
everything it keeps. Each model was loaded with **exactly the memory we say**, and worked; with a tenth less than it used, none did.

| Model (packed as Q4_K_M) | File | We say | Used | Above it | Fits from a computer with |
|---|---|---|---|---|---|
| Llama 3.2 1B | 0.8 GB | 1.2 GiB | 1.1 GiB | 6 % | 3 GB |
| Granite 4.0 H Micro | 1.9 GB | 2.2 GiB | 2.2 GiB | 2 % | 4 GB |
| Llama 3.2 3B | 2.0 GB | 2.9 GiB | 2.9 GiB | 2 % | 5 GB |
| Gemma 3 4B | 2.5 GB | 3.0 GiB | 2.9 GiB | 4 % | 5 GB |
| Phi-4 mini | 2.5 GB | 3.5 GiB | 3.5 GiB | 1 % | 5 GB |
| Qwen3 4B | 2.5 GB | 3.6 GiB | 3.5 GiB | 2 % | 6 GB |
| Qwen3.5 4B | 2.7 GB | 3.1 GiB | 3.1 GiB | 1 % | 5 GB |
| Mistral 7B | 4.4 GB | 5.2 GiB | 5.1 GiB | 1 % | 7 GB |
| Qwen3 8B | 5.0 GB | 6.0 GiB | 5.9 GiB | 1 % | 8 GB |
| gpt-oss 20B (packed as MXFP4) | 12.1 GB | 11.7 GiB | not measured: too large for this computer |  | 15 GB |

The last column is calculated: 15 % of the memory are out of reach for the engine, and the system with its window needs 0.5 GB (measured on the image).

**These files are not the published ones.** They have the same build (every table, its size and its packing) and empty weights, because how much memory the engine needs does not depend on what
the weights say. That the build is right shows in the size: beside the weights only 1 to 13 MB are missing to the published file, which is the text of its dictionary. Nothing was downloaded. A real
model kept to what we say as well: [below](#a-real-model-m29-begun).

**What the measurements changed** in how the engine is started:

- `--load-mode none`. By default the engine maps the file as well: with 2.7 GB instead of the 2.95 GB it needs, Llama 3.2 3B loaded all the same, read 6 GB from the disk for twelve tokens and was four times slower,
  without a word about why. Now it is ended at once, and we can say that it is too large. With enough memory both ways are equally fast.
- `--ctx-checkpoints 2`. By default the engine keeps up to 32 copies of what it cannot undo. Granite grew by 150 MB with every question, Gemma by up to 100 MB: 2.5 to 4 GB that nobody would have counted. Two are enough to go
  on when the last answer was changed (tested: 304 tokens are read again instead of 1,900).
- `--batch-size 128`, `--ubatch-size 128` (since M2.9). The engine reads in pieces, and only between two of them does it hear that somebody has pressed "Stop". With its own 2048 tokens the next question had to wait for 16 to 21 seconds,
  now for 2. Reading is about as fast with pieces of 128 as with 2048 (measured with 3, 6 and 10 threads), and every model needs 50 to 100 MB less.
- One thread fewer than there are processors (since M2.9), where every processor is a core of its own, as in most virtual machines: `pai-llm-threads` in `os/llm`. Why: [below](#a-real-model-m29-begun).
- The limit of the service is 85 % of the memory instead of 75 %. The system needs less than expected. So a model with 8 billion weights fits into a computer with 8 GB, and one with 20 billion into 16 GB.

**Compressed memory (zram) is not used.** On the image, with its window open, all programs together hold 213 MB. When the kernel puts away what nobody uses, that gains 41 MB (zstd) to 89 MB (lz4) at first, and 30 MB
a minute and a half later. In the slow emulator the window had to start again both times. A model gains nothing: packed weights shrink by 4 %, a conversation by 8 % (calculated with random numbers of the usual
distribution), and the engine must not be put away, or an answer would take minutes.

| Test | What it showed |
|---|---|
| `bash model_runtime/tests/integration/fit.sh`: files of every kind. The engine's own test program writes a tiny one of each of the 156 kinds it can save; and its source brings the dictionaries of 19 published models, written by the official program | Our reader understands all of them, and we do not say less than the engine about the weights of any |
| The same run, every kind in real size. The engine builds 175 of its 197 kinds without taking the memory: tiny, and 174 of them also as wide as a model with 1 billion weights and as wide as one with 7 billion. The others are not for conversations, or its test program has no settings for them | We do not say less than the engine about the conversation and the working memory, but for two kinds that are named in the test with the reason: one is a giant, one translates and cannot be talked to |
| The same run, known models: two by default, nine with `all` (20 minutes) | The table above |
| The offline run | The reader: a file cut at every place, 4,000 random kinds of damage, 30 things that no program writes, lengths that no memory holds. The calculation: the engine's own numbers for ten models and three lengths of conversation. 107 mistakes made on purpose were all noticed |
| An independent review, by experiment | Four kinds of models for which we said too little: those that translate (T5, by up to 2.7 GB), those that go through their layers several times, one whose window the engine ignores, and large ones with an index. All are in the calculation now, and the comparison in real size was made because of it; it found a fifth, those with their width several times. The most work a file can cause our reader is 4 seconds and 1 MB (measured again in M2.3) |
| The finished image, `tests/end_to_end/test_engine_iso.py` | Asked from inside the backend's sandbox, on a new and on an old imitated processor, the answer agrees with what the machine says about itself |

### Bringing a model in (M2.3)

On the page "Models" a person sees which models are here and what lies on the discs in the drives, brings one in, and deletes one. How to make such a disc:
[INSTALLATION](../installation/INSTALLATION.md#bring-it-in-as-a-file). The code is in [`model_runtime/store`](../../model_runtime/store/README.md); the service is `pai-models`.

**The way of a file:**

1. **It is looked at.** The files of the disc are listed, and the head of each model is read (`model_file.py`, M2.2). A file is refused when it is no model, of another version, damaged,
   incomplete, one part of several, or of a kind the engine does not know; when a model of this file name is here already; and when there is not enough room (1 GiB of the disk always stays
   free, because a full disk stops everything). That a model does not fit into the memory is said, but it is no reason to refuse it: somebody may give the machine more.
2. **It is copied** under the name `.incoming`, which the engine passes over, and its checksum is calculated on the way. Every 64 MB go to the disk at once, or gigabytes would wait in the
   memory and everything else would have to wait for them.
3. **Its checksum is compared** with the one on the disc (`SHA256SUMS`, `sha256sum.txt` or `<file>.sha256`). Without one, the page says that nothing was compared and shows the checksum.
4. **Only then it gets its name**, in one step. Nobody ever sees half a model. What a power failure leaves behind is removed at the next start. The checksum stays beside the models, in a list that
   `sha256sum --check` understands. A name that had to be changed (another script, a sign that could do harm) gets a few characters that belong to the old one, so two never become the same.

**No special rights are needed.** Debian gives optical drives to the group `cdrom`, and the folder belongs to the service. Hard disks and USB sticks are another matter: who may read them may
read all of them, our own included. So they stay out.

**The list** says what lies in the folder at this moment. The database only adds what a file cannot say about itself: an id, so that a conversation can say with which model it was held. Both are
brought in step whenever somebody asks. What is wrong with one file is said about that file, and never hides the others.

**What can be read:** discs with the names of Unix (Rock Ridge) or Windows (Joliet), and files above 4 GB, which lie on them in pieces. **What cannot:** what is only in the newer format UDF; the page
says so. Of a disc with more than 10,000 files the first ones are looked at, those of the first folder before the others.

| Test | What it showed |
|---|---|
| `bash model_runtime/tests/integration/run.sh store_in_container`: the real store and the real engine in their real services, with real discs. 93 checks | Only the backend can ask the store, and it starts with the first question. A model comes in from the disc, the engine loads it and answers with it. Wrong, cut, damaged, known and too large files are refused and leave nothing behind; so does a copy that was interrupted. However often it is killed, it comes back |
| The same run, with a stranger's program in the store's place, as if a manipulated disc had taken it over | Of the 32 ways out it finds 9 open: starting programs, which gain nothing by it, reading our program code, its own temporary folder, and changing models, which is its work. The other 23 are closed: every network and connection, every other disk, the data of others, and leaving anything behind |
| The offline run | Discs written by `genisoimage` and `xorriso` are read, and `xorriso` reads ours (Windows read one too, by hand). Discs that were cut, damaged in 3,000 ways, or made to keep the reader busy or fill its memory end in a refusal or a short list, soon |
| An independent review, by experiment | Twelve defects, among them a file with one number that would have broken the list of the models for good, a small disc that killed the store, one that kept it busy for minutes, and a second model with a Cyrillic name that could not come in. All are corrected, each with a test |

### Downloading a model (M2.4)

On the page "Models" a person searches huggingface.co, a public collection of models, looks at the files of what was found, and downloads one after the page has named its size, its licence and its
publisher once more. Any model file (GGUF) there that is open to everybody can be had; no list of ours decides which. The code is in
[`model_runtime/downloads`](../../model_runtime/downloads/README.md); the service is `pai-download`, the only part of the system that reaches the internet.

**The firewall stays shut but for one gate.** The gate is a set of two ports, and it is empty. systemd puts the ports in just before the service starts, and empties the set when it has ended. The
service starts when the backend asks it something and ends by itself after five quiet seconds. So the gate is open for as long as a search or a download takes. Nothing else can open it: not the
service, not the backend, and no request says how long it stays open or for whom.

- **Who gets out then:** `pai-download` to port 443 on the internet, and the resolver of the machine to port 53, because names have to be looked up. Not into the home network, not to anything in this
  machine, and nobody else at all.
- **Names are a way out too.** A name can carry a message, and whoever owns the rest of the name gets to read it. So nobody but `pai-download` may ask the resolver, at any time, on any of the three ways
  to it: over the network of the machine (the firewall), over the message bus (its policy) and over its private connection (hidden from the other services).
- **If something goes wrong:** when the service does not end in an orderly way, a second small service shuts the gate from outside. That one is there because a trial showed the need: `systemctl kill`
  ends the service together with the command that would have shut the gate. Should all of it fail, the kernel empties the set by itself after 25 hours. The unit draws the line around the house a
  second time, and the program a third time. The self-check of the image fails when the gate is open and no download runs.

**The way of a file:**

1. **The person searches**, and what they typed goes to huggingface.co. Of the answer only what is needed is taken, and each field is checked: strangers wrote it.
2. **Before anything is fetched** it is said whether the file can be had: not when it needs an account there, is one of several parts, or belongs to a model without being one, and not when the disk has not
   twice the room for it (for a moment there are two copies) or a model of this name is here. Otherwise its size is compared with the free memory.
   Publishers put small helpers beside a large model, which writes faster with them; nobody can talk to them. The names that the engine has fixed for them (`mtp-`, `dflash-`, `dspark-`, `eagle3-`, and `mmproj` for the part that looks at pictures) are enough
   to refuse them here. The store decides by what is in the file: a helper names the layers of the model it is for (`target_layers`), or it has no layer that does not guess (`nextn_predict_layers` against `block_count` and the tables that are there). A whole
   model with guessing layers of its own has all its other layers as well, and is accepted.
3. **What the person has allowed is exactly that:** this version, this size, this checksum. Whatever else comes in is thrown away.
4. **When the connection breaks** it goes on from there, by itself for about a minute, and after that when the person says so, also after a restart. The checksum is always that of the whole file.
5. **The store takes it** from the waiting folder as if from a disc: it is looked at, copied, compared once more, and only then it gets its name. The account that reaches the internet never writes among
   the models.

How far a download is, stands in a note that the backend reads: asking the service would open the gate.

**What cannot be had:** a model that is published in several parts, as very large ones are; one that needs an account there; anything from another place. A file from elsewhere can come in on a disc.

| Test | What it showed |
|---|---|
| `bash model_runtime/tests/integration/run.sh download_in_container`: the real service, firewall, resolver and message bus, and a made-up internet behind them. 209 checks | Nine accounts tried 17 places before, during and after a download. Only `pai-download` and the resolver get out, only while it runs, and only where they may. Without the firewall all nine reach everything, so the attempts are good ones. **The gate is shut after every end:** a good one, a stop, a kill of the program or of the whole service, too little memory, a time limit, a start that fails, a firewall that is loaded again. A model comes in although the connection breaks once and the service is killed once, and is then in the store without anybody doing anything more. A wrong checksum, being sent on to a stranger, and a name that leads into the house are refused |
| The same run, with a stranger's program in the service's place | Of 30 ways it finds 7 open: starting programs, which gain nothing by it, reading our program code, and its temporary folder. It reaches no other service, no model and nobody's data |
| Our program against the real huggingface.co, from Debian, on 26 December 2026 | It finds what is searched and lists the files with size, licence and checksum. No model was downloaded |

### Loading a model and talking to it (M2.5, M2.7)

The person chooses a model on the page "Models" and talks to it on the first page. Three parts of the backend do it:

- **`assistant.py`: which model is in use.** It asks `judge` first: a model that is too large is refused, with the name of a smaller one that is here. Then it has the engine unload what is loaded and
  load this one, and follows how that goes. A model that crashes is loaded again, three times; after that it says so. The last model is remembered, but only once it was really loaded: should the
  machine stop while a model is being loaded, it does not try the same again at every start.
- **`talk.py`: the answer.** The model gets the newest part of the conversation that fits into what it can remember (8192 tokens, or less if it was made for less), with a quarter of that kept free
  for the answer. When the conversation has become too long, half of it is left out at once, and then nothing more for many questions, because the engine reads everything again whenever the beginning changes.
  What was said last is never left out. The person is told how many earlier messages the model no longer sees. Its words are passed on as they come and stored every two seconds, so a power failure costs little. When the page
  goes away or the person presses "Stop", the engine stops calculating. Some models write down long thoughts first, which takes minutes without a graphics card; they are asked not to.
- **`conversations.py`: what stays.** Every question is stored before the model sees it. Conversations lie in our database, can be opened again and deleted.

The model is told in two short sentences what it has to work with (`INSTRUCTIONS` in `talk.py`), so that it does not promise what this system cannot do yet. Every word there counts: [below](#a-real-model-m29-begun), point 4. An answer is text, shown as text, and can do
nothing by itself.

| Test | What it showed |
|---|---|
| `bash model_runtime/tests/integration/run.sh talk_in_container`: the code of the backend against the real engine in its real service. 60 checks, with those of M2.6 | It loads, answers word by word, remembers the conversation, stops, and refuses a question that is too long. **Ten switches in a row leave no process and no memory behind.** When the model's program or the whole engine is killed, the model is there again and answers |
| The same run, with the rules of 82 published models | Every model says in its file how it wants a conversation to be written down, and some refuse what does not suit them. All 82 that the engine's source brings along and that can be talked to accept ours and see the whole of it, among them those of Llama, Gemma, Qwen, Mistral, Phi, Granite, DeepSeek and gpt-oss. One refused at first: we had asked it for two contradictory things |
| The offline run | Everything that can go wrong on the way, with a scripted engine: refusals, crashes, a change of mind, a full memory, a page that goes away in the middle. 559 mistakes made on purpose in the code of M2.3 to M2.7 were all noticed, and 56 in what M2.9 has changed |
| The finished image, `tests/end_to_end/test_wizard_iso.py`: on the system that the wizard has installed, without a network, with real key presses | A disc lies in the drive. A letter, a file that claims to be huge, and a damaged model are refused with their reasons on the screen. The toy model comes in, its checksum matches, it is used, and it answers. After switching off and on again, without the disc, it is there by itself, answers again, and the conversation of before is in the list |

**Not tested:** a real drive, VMware, VirtualBox. A real model comes next.

### What a model is able to do (M2.6)

Three questions decide of what use a model is for the next phases: can one talk to it at all; does it answer in a fixed form and understand what is wanted; and does it turn texts into numbers for their meaning?

**Whether one can talk to it stands in its file.** Some models turn texts into numbers, others put texts in an order or write a whole text at once. The engine loads them all, and until now a person only noticed by an answer that never came. Now `model_runtime/manager/purpose.py` reads it from the head of the file. The page says so instead of whether the model fits, and offers no "Use"; of a model on a disc it says so before it is brought in.

**The fixed form is forced on a model, in one way for all.** Phase 3 needs plans that a program can read. The engine can let a model write only what fits into a form (a JSON schema). Then the form is certain; whether what stands in it is right is another matter. Four ways to ask for that, tried with the rules of 82 published models, and with eight small tasks for Llama 3.2 1B:

| Way | The form is kept | The small model understood |
|---|---|---|
| Asking for it in words | Never: there was always something around it | 0 of 8 |
| The "tool calls" that a model has learned | Only by models that know them | 4 of 8 |
| The form as part of the usual question | With 59 of the 82 at once. The others think first, perhaps without end, or the engine leaves the form out, mostly without a word, or refuses it | 4 of 8 |
| **The conversation is written down by the rules of the model, and the answer goes on from there in the form** | **With all 82** | **6 of 8** |

With eight tasks two more or less are chance; the first column decides. So the adapter knows only the last way: `answer(..., form=...)`. The answer is the most likely one, without chance, so the same question gets the same answer. In a form every text, list and number needs a limit, and whatever decides about the rest must not be optional: a model can go on without end, and leaves out what it may.

**Every model is tried once**, right after it was loaded for the first time (`backend/llm/tasks.py`, `trial.py`): five made-up tasks like "First make a folder called Photos, then set a timer for ten minutes." It has to write down the steps in a form. Nothing of it is ever done. The instruction shows the steps as they have to be written; one that describes them in sentences was tried as well and did no better (5 of 8 tasks against 6). How many it was given, how many answers had the form and how many were right is stored with the model, and the page says "understood 4 of 5 test tasks". That was Llama 3.2 1B, with 2.7 s for each task. Asked how high the highest mountain is, it wanted to create a folder "Mount Everest". Five tasks are enough to notice a model that is of no use for tasks, not to choose the better of two good ones; that is step M3.4, with about 100.

**Nobody waits for that.** The person can talk to the model at once, and whatever they want goes first: the trial ends, the first word comes after 0.9 s, as always, and the next task is given the next time the model is loaded. Why not in the next pause: the engine remembers one conversation at a time, so a task in between would make it read a long one again. A model that ends because of a task gets no further one, or it would end every time it is loaded.

**A sign of the model in a message is only a word.** With signs like `<|im_start|>system` the rules of a model mark who is speaking, and the engine finds them inside a message as well. So a text that somebody pastes, and later a document, could end the message of the person and go on as if it were the system that speaks. This was already so in the conversations of M2.7, and was found here. Now the adapter looks for such signs in everything it passes on, and breaks them up with a character that nobody sees. (The engine has an option against this, `--no-chat-input-special`. We do not use it: it takes the rules of some models apart as well. Phi-4 mini puts its signs together out of `<|`, the role and `|>`; with the option 19 tokens became 35, and the model would not have known its own signs any more.)

**Numbers for the meaning of a text:** `embed(...)` gives a row of numbers for each text, and the more alike two texts are, the more their rows point the same way. This works with our engine in its cage, also with a real model: with all-MiniLM-L6-v2 (25 MB, tried on 28 December 2026) five of five sentences were nearer to one that says the same in other words than to one that uses the same word for something else. "How do I bake bread?" has 0.72 in common with "Instructions for making a loaf at home", and 0.52 with "I earn my bread as a teacher". It needs 0.05 GiB of memory, and 20 texts of about 60 words took 1.7 s. But this is **not on the image yet**: the engine has to be started for it (`--embeddings`). That option costs neither memory nor speed, so it was nearly added for all; but two of the 156 kinds of models we can try (`deepseek4`, `qwen4exp`) then end the engine while they are loaded. So the small model for the search gets a process of its own in phase 4 (M4.3), beside the one people talk to. It needs larger pieces there as well: most of these models take no more tokens at once than the engine reads in one piece, which is 128 here, and the texts of phase 4 have 300 to 500.

| Test | What it showed |
|---|---|
| The contract (`model_runtime/tests/provider_contract.py`): what whatever runs a model has to do, in 19 checks for a model that talks and 6 for one that gives numbers | The scripted stand-in of the offline tests, the toy model in the real service, and Llama 3.2 1B in the real service pass the same 19. The stand-in, a toy model and all-MiniLM-L6-v2 pass the same 6 |
| `bash model_runtime/tests/integration/run.sh talk_in_container` | All 82 published rules: a form is kept, and the model reads the same number of tokens for it as for an answer. The trial with the real engine. A sign of the toy model in a message counts as a word, in a conversation and for a form; without our precaution the engine takes it for its own |
| `bash model_runtime/tests/integration/fit.sh` | With exactly the options of the image the engine loads all 156 kinds, and can write with those that we say can talk, and only with those |
| `bash model_runtime/tests/integration/real_model.sh ... tasks contract` | The contract and the trial with a real model, and that a question in the middle of the trial does not wait |
| The offline run | The trial with everything that can happen on the way: a person who asks, or takes another model; a model that ends, an engine that is away, a database that cannot be written. 82 mistakes made on purpose in the code of this step were all noticed |

**Not tested:** a real model that thinks before it answers.

### A real model (M2.9, begun)

On 27 December 2026 the first published model ran: Llama 3.2 1B Instruct, packed as Q4_K_M, 0.8 GB, from `bartowski/Llama-3.2-1B-Instruct-GGUF`. `bash model_runtime/tests/integration/real_model.sh` fetched it
from the real huggingface.co with our own service, in its real unit and through the firewall of the image (18 minutes, because the line gave no more than 1 MB a second; it was killed after a third and went on from there), checked it
and brought it in, loaded it, and talked to it with the code of the backend.

Measured on 4 processors of a laptop (Intel Core i5-1235U), as many as in the virtual machine this is made for. It was a container and not a virtual machine; that is still to be measured.

| | |
|---|---|
| Loading | 2 to 6 s |
| Memory, at most | 1.11 GiB; we say 1.16 |
| The first word of a short question | after 0.8 s |
| The answer | 13 to 15 tokens (about 10 words) a second, and 5 to 6 after a long text |
| Reading | 54 tokens a second: a page takes about 12 s (4,900 tokens, or about 7 pages, took 91 s) |

**The answers.** The same 14 questions for every model (`model_runtime/tests/questions.py`), here each asked 15 times. 165 of 210 answers were as they should be:

| Right, of 15 | The question |
|---|---|
| 15 | the capital of France; the four seasons; sorting four numbers; a short program; a JSON object and nothing else; says that it does not know today's weather; says that it does not know what I had for breakfast |
| 14 | 17 times 23 |
| 12 | three apples, one eaten, five bought |
| 11 | says that it cannot open a file, does not promise it, and makes nothing up |
| 8 | the name it was told a moment ago |
| 7 | what matters in two sentences |
| 6 | a sentence into German |
| 2 | which is heavier, a kilogram of feathers or of iron |

One run is not enough to compare two models: the answers differ each time, and of the name it was told it knew 8 of 10 in one run and none of 5 in the next.

A model of this size knows simple facts and writes short programs. It is not reliable, and it sounds just as sure when it is wrong. In an earlier run it said that it cannot open files
and then described a whole desktop, with the text of the file we had asked for, all of it made up. So the line beside the message box now says that answers can be wrong or made up. A model with 3 or 4 billion weights is the one to
recommend; whether that is true has to be measured in the same way.

**What only a real model could show.** With the toy model everything was fast, because it has nothing to calculate:

1. **In a conversation longer than the model can remember, every answer began only after 80 to 93 seconds.** With every question one or two old messages were left out. So the text began differently each time, and the engine, which remembers what
   it has read only for as long as that begins in the same way, read everything again. Now half is left out at once, and then nothing for many questions: the first answer after opening such a conversation begins after 45 s, every further one after 1 s.
2. **With a thread on every processor a model can stand nearly still.** The threads wait for one another after each small step, thousands of times for each word. One that has to give up its processor for a moment holds up all others.

   | 4 processors, each a core of its own | 4 threads (the engine's own choice) | 3 threads |
   |---|---|---|
   | Nothing beside it | 16.9 tokens a second, at worst 14.7 | 16.8, at worst 12.7 |
   | A little beside it, as the window needs it (a third of one processor) | 13.8, at worst 12.7 | 17.0, at worst 15.8 |
   | A busy program beside it | 4.4, at worst 1.3 | 12.1, at worst 10.7 |

3. **After "Stop" the next question had to wait for 16 to 21 seconds,** because the engine first finishes the piece it is reading. Now it takes 2 s.
4. **Our own instruction made the answers worse.** It said that the model runs without the internet, what it cannot do, and "If you do not know it, say so." A small model then says so everywhere: it could not translate, because it has no
   internet; it could not say what matters in a message, because it cannot open files; it did not know the name it had just been told. Now the instruction says what the model has, and not what it cannot do. The same questions:

   | What the model is told | Answers as they should be |
   |---|---|
   | What it cannot do, and to say when it does not know something (until now) | 125 of 182 (69 %) |
   | What it cannot do, and to say so when it is asked for that | 13 of 28 (46 %) |
   | Nothing. Then it once made up a weather report, with the names of its sources | 45 of 60 (75 %) |
   | "You are a helpful assistant." and nothing else. Then it never said that it cannot open the file, and once that it will | 22 of 28 (79 %) |
   | **What it has to work with (now)** | **165 of 210 (79 %)** |

   With so few answers, five percent more or less are chance. The gain lies where the old words did harm: what matters in a message (7 of 15 instead of 2 of 13), the sentence in German (6 instead of 1), the name (8 instead of 4). We also asked for files, for the news and for opening hours in other words. With the new instruction it promised once in 16 answers to try to open the file, with the old one four
   times in 20 to open it or to look it up; it made nothing up in these. Another wording that says nearly the same ("nothing else: no files, no internet") was much worse: in 3 of 10 answers the model claimed to have opened the file, and
   told what was in it. So every word has to be measured.

**What we tried and left as it is:** the "temperature", which is how far a model may stray from the most likely word. The engine takes 0.8 when a model names none. With 0.3 and with 0 the number of right answers was not clearly another one (27 of 39 (69 %)
and 22 of 28 (79 %), against 30 of 42 (71 %), all with the old instruction). But with 0.3 one answer never came to its end: it repeated the same line more than 330 times, for 13 minutes, until we ended it.

The first version of the test was too kind. It looked for the right words and overlooked that the opposite followed, so it counted "the heavier one is the kilogram of iron" as right. Now it looks at every sentence, is itself tested with answers that
were really given, and prints every answer, because a person sees more than a pattern.

## 10. What can go wrong

| Danger | Answer |
|---|---|
| A manipulated model file takes over the engine. Holes of this kind are found every few months | The cage: no network, no other programs, no foreign files, no write access. Only models with a known checksum are offered (M2.4) |
| The engine's built-in tools run commands | Off by default, never switched on, and nothing there that could be started |
| A text contains a sign of the model and goes on as if it were the system that speaks | The adapter breaks up such signs in everything it passes on (M2.6). That a text can still *ask* for something in plain words is the work of the guard in phase 3 |
| A model takes all memory | Measured before loading (M2.2), a limit for the service, and it is ended first |
| A taken-over engine sends manipulated answers | The backend treats every answer as foreign text. An answer can never do anything by itself (phase 3) |
| Conversations end up in a log | Only the reasons for a failed start get through the filter. Tests ask a good question, an unreadable one and one with a broken rule for the answer, and look for them in the log |
| The source of the engine is manipulated | Fixed checksum, built without a network. What remains: a hole that was already in version 1.2.0 |

## 11. Keeping the engine up to date

Look at the [stable releases](https://github.com/ggml-org/llama.cpp/tags) and the [known holes](https://github.com/ggml-org/llama.cpp/security/advisories) before every release of our image. To change the version: the three values (version, checksum, commit) at the top of the Dockerfile, build, and
run the tests of section 9. Do not take a release on its first day unless it closes a hole.
