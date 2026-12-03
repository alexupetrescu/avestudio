# AVE Photo Desk

A local Docker workflow for the JPEGs you already selected and exported. The
website supplies classroom identities, package orders and reference portraits.
Photo Desk proposes assignments using YuNet + SFace, lets you review
them, and makes sorted, renamed, byte-for-byte copies. Multiple prints become
multiple JPEG files. Card 2 is excluded.

The initial workspace is empty. Choose website ZIPs, inspect the detected
schools, and choose a JPEG folder for each school. Import for review first, or
explicitly choose Import and process schools. Processing checks portrait
usability before scanning and recognition. Export and website delivery remain
separate manual actions. Tests use synthetic fixtures.

## Start locally

Start Docker Desktop. From PowerShell:

```powershell
Set-Location D:\Web\avestudio\photo_workflow
.\start.ps1
```

Open <http://127.0.0.1:8787> and click Start a school. Select one or several
website ZIPs together. The form detects schools and classrooms before saving
anything. Choose a folder for every selected school using Browse folders or
paste its Windows path. There is no preset photo folder.

The local folder helper binds only to 127.0.0.1:8786 and accepts folder
requests only from Photo Desk with its current local token. The helper adds
only explicitly selected folders as read-only Docker mounts. Browse folders
opens a dialog inside Photo Desk with drives, folders, a location box and
name filtering. It does not launch a separate Windows dialog. Quoted Explorer
paths and file URLs can also be pasted directly. Browsing does not hold the
mount lock; a busy mount fails promptly rather than blocking another request.
Adding a folder
briefly restarts the web container and is blocked during queued/running work.
Mount records are saved privately in `.host/`, excluded from Git and images.
`start.ps1` starts this helper in the background. Output stays in `output/`
(or WORKFLOW_OUTPUT_DIR). The old WORKFLOW_INPUT_DIR setting is no longer used.

CPU is the default, with four processing threads and container limits of six
CPUs and 6 GiB RAM. Adjust these in `.env` if needed. One processing operation
runs at a time. Pause finishes the current file; a restarted app leaves
interrupted operations paused. Completed face detections are cached locally.

Recognition uses OpenCV YuNet detection and SFace features on the local CPU.
The Docker build downloads pinned, SHA-256-verified ONNX models and their MIT /
Apache 2.0 licences; inference requires no internet connection, recognition
service or paid licence. See `THIRD_PARTY_NOTICES.md`. The former `-Gpu` flag is
accepted for compatibility and uses the same CPU engine.

Faces are detected at up to 2048 pixels on the long edge. The bounding boxes
and five landmarks are mapped back to the original image, then SFace aligns
and extracts each face from the full-resolution pixels. Small and very soft
faces remain unassigned. Quality checks measure image detail, not identity.
The initial distance/lead settings are conservative starting values, not an
accuracy guarantee; review a representative pilot before full processing.
The face detector uses a 0.90 detection-score cutoff. This decides whether a
region contains a face; it is independent of the SFace identity distance and
runner-up margin. Detection-cache identifiers include the detector settings,
so failed checks from an older cutoff are not reused after a correction.

Calendar/card matching also uses human-approved ordinary photos from this
batch as additional examples. Only a single assigned child and a single
usable detected face qualify; source checksums are verified, conflicting
duplicate labels are skipped, and unapproved predictions never teach new
matches. Ordinary-photo matching and the pilot still use the original portrait
references, so a reviewed pilot image does not become its own test reference.
The identity threshold and runner-up margin stay unchanged.

After approving source photos, use **Recheck calendars & cards** in Match &
review to retry only unassigned designs. Existing approvals, manual corrections,
rejections and ordinary-photo assignments stay saved. An unambiguous camera
filename retained in a design may link it to a confirmed source photo when
face recognition is inconclusive; duplicate/contradictory sources remain for
manual review. New assignments are pending and distinguish source links from
face suggestions. Designs with no confirmed evidence remain unassigned. They
need a confirmed source photo, a better reference, or manual assignment.

Stop the app without deleting workspace data:

```powershell
docker compose -f compose.yaml stop
```

Do not use `down -v` unless you intend to remove imported jobs, references,
review decisions. Output JPEGs remain in the output mount. Models are included
in the built image.

## Website export — only when your data is ready

The website changes must first be deployed through the repository's normal
release process. The additive migration is
`schools.0011_local_workflow_deliveries`; collect static files as usual. No
production deployment or migration is part of creating this local tool.

In Django admin:

1. Open **Classes**, select the classes from the school/session you want, and
   choose **Export references and orders for local photo workflow**.
2. Alternatively, open one class and click **Export for local photo workflow
   (ZIP)**.
3. Save `avestudio-face-job.zip`. In Photo Desk, click **Start a school** and
   choose that file, or select several classroom ZIPs together with Ctrl/Shift.
   Schools are detected and split into separate batches, each with its own
   JPEG folder. Include all classrooms from the same school for comparison.
4. To extend an existing batch, open it and click **Add classrooms to this
   batch**. Select the additional classroom ZIPs. Existing scanned files and
   reviews stay saved. Unchanged repeated classrooms are ignored, so a combined
   ZIP can also contain classrooms already imported. An overlapping changed
   classroom export should use **Sync with avestudio.ro** instead of Add classrooms.

## Website import wizard and resync

After the website connection update is deployed, open **Photo Desk import
wizard** from the website's Classes admin page (or `/admin/photo-desk/`). It
lists the available schools, sessions, classrooms, child counts and recorded
portraits. Create a temporary read-only access code for Photo Desk, then choose
classrooms and pull their data directly in the local app. Creating a code requires your
normal staff login, export permissions and CSRF verification. Codes expire
after one hour; deactivating the user or removing export permissions also
disables them. The connection cannot modify website records or publish albums.

In local Photo Desk, click **Start a school → Connect to avestudio.ro**,
paste that code, and click **Load available classrooms**. Filter by school,
classroom or session and select individual classes or a whole school/session.
Only your selected classes and reference portraits are downloaded for preview.
Already saved classrooms link back to their batch for resync. Nothing is
imported or processed just by connecting. Continue by selecting the detected
schools and their JPEG folders. The code stays in browser memory, never the
workspace database, files or URL. All connection requests use the fixed HTTPS
website destination; redirects are refused. Downloaded ZIP import remains an
offline alternative.

For admin corrections, open the saved batch and click **Sync with avestudio.ro**.
Choose a fresh ZIP or **Check avestudio.ro** and select the classrooms to
refresh. Review the list of added/removed children, corrected names, package
quantities, portrait changes and classroom definitions, then click **Apply
these updates**. Only existing classrooms present in that refresh are updated;
absent classrooms stay saved, and other classes in the ZIP are ignored.

Matching uses stable child IDs. Name and package corrections preserve photo
approvals, selected JPEGs and custom print recipes. Locally chosen reference
portraits remain in use. Roster or effective reference changes flag recognition
for a rerun; changed child identities require their assignments to be reviewed.
Removed children lose their local image associations, while remaining children
in shared images retain their approvals. Fresh children need references and
matching. Resync never starts recognition automatically.

A private recovery snapshot of the previous document, settings and image
assignments is saved under the batch's `imports/.../resync/.../before.json`;
existing reference files are retained. The database update is atomic, and an
outdated preview or older changed export is rejected. Reuploading unchanged
data is a no-op. Previous output folders remain intact, but a new export is
required to fulfill changed names or print orders.

The local SQLite database is `/data/workspace.sqlite3` in Docker's persistent
`avestudio-photo-workflow_workflow-data` volume. It stores the imported rosters,
orders, references, checks, matching cache, settings and review decisions.
Reference images live alongside the database in the same volume. Closing the
browser or restarting/rebuilding the container preserves these saved batches;
reopen one from the **Classroom library** main page. The source ZIP need not stay in the
JPEG folder. This is local storage, not a backup on the website.

The library shows each imported classroom by its own name, school and session.
Search or filter by school/session, sort by recent work or name, and browse
18 classrooms per page. Repeated imports of the same classroom are grouped in
one card with a saved-batch selector; their references and reviews remain
independent. Opening a classroom from a combined import opens its shared batch.
The sidebar contains the library link and current batch only.

## Review classrooms and what remains unsorted

The default review shows a classroom contact sheet, grouped by child with the
reference portrait beside the child's name. All assigned images appear together,
including print designs. Use Not this child to remove a wrong association;
files with no remaining assignment move into Unsorted images. Approve a child
or the whole displayed classroom after checking it, without approving 24-file
pages. Shared images retain separate confirmation for each assigned child.

Open a child and click **Add photos**, or **Choose from unsorted** when the child
has no images. The picker starts with this school's unsorted images. Search by
filename/folder, filter by image type, select across pages, and use **View
larger** to compare an image beside the child's reference. **All school images**
also allows adding shared photographs already assigned to another child.
Adding images preserves their existing assignments and confirmations; the new
child assignment stays pending until you approve it in the classroom review.
Manual additions survive recognition reruns. Originals remain unchanged.

Unsorted images covers the school batch and is available after every run or
classroom review. It includes unassigned/error files and reports files not yet
matched. Rejected files and excluded Card 2 designs are deliberately omitted;
they remain accessible through All files / corrections and their status filter.
Previously confirmed assignments survive reruns and adding classrooms. There
is no automatic approval. Calendars/cards are excluded from parent albums.

Export requires staff access plus view/change permissions for classes,
children and reference portraits. It includes stable child/session IDs, order
quantities, package definitions, sibling flags, reference image bytes and existing
compatible 128-dimensional SFace vectors. Website matching and Photo Desk use
the same pinned YuNet + SFace implementation. Older FaceNet ZIPs remain readable
for their portraits; their incompatible vectors are never used for recognition.
Photo Desk checks the portrait images locally. PINs, teacher contact details and website/storage
credentials are omitted. No missing vectors are calculated during export.
References from explicitly linked permanent child identities can be reused
across sessions. Missing references appear as notices. Use **Sync with
avestudio.ro** for a refreshed existing classroom; additional classrooms can be added
to the current batch explicitly.

An explicit management-command alternative is available on a machine running
the website backend:

```text
python manage.py export_face_job --class CLASS_UUID --class ANOTHER_CLASS_UUID --output face-job.zip
```

It refuses to overwrite an existing ZIP. This command is provided for later
manual use; the local Docker app does not invoke SSH or require server keys.

## Match and review

**Cu frate/soră** marks one combined family record with one shared order and
digital album. Enter both names on that record; package quantities still count
ordered copies, not detected people. The flag is available in admin, CRM, the
teacher order form and local classroom/print review. New-session roster copies
retain the flag. Local changes apply to that saved batch; website flags arrive
through the existing import/sync flow.

A shared enrollment needs a clear reference with both siblings, or explicitly
labelled individual references retained by a staff-approved record merge.
CRM and admin also support a separate **Prenume frate/soră** and a separate
portrait upload for each named child. Both portraits are exported with stable
person labels into the same family record. Photo Desk displays the two names
beside their reference images and keeps one shared order and album.
Photos of either sibling and of both are assigned to that same family record.
Calendar suggestions require evidence of both enrolled siblings; an unrelated
second person or two occurrences of the same identity do not qualify. If the
engine cannot verify a calendar, inspect it in the picker and explicitly select
it to confirm both children. Existing pre-flag calendar choices need that check.
The app never creates a new calendar JPEG. Other photo products keep their
ordinary technical/variety suggestions. Cards and calendars remain print-only.

Explicit website sibling merges include prior record IDs so local resync can
transfer both children’s approved images to the retained family record without
doubling its package. Other sibling records are not inferred or merged by name.

1. Import the classrooms. Reference usability is checked before any JPEG
   matching. Each child shows **Ready**, a specific problem, or **Not checked**.
   Use **Check references** for an older saved batch. **Choose better photo**
   lets you drag and drop one JPEG, PNG or WebP portrait (up to 64 MB), browse
   for an upload, or choose an ordinary scanned JPEG. The
   replacement is saved locally and checked immediately; it does not change
   the website. One usable reference is sufficient when a child has several.
   Fix unresolved children or explicitly skip them for automatic matching;
   manual assignment remains available. This check verifies a detectable
   single face with sufficient size and detail, not the identity of the child
   in the photograph or proven recognition accuracy.
2. Select every classroom whose images are in the school's chosen folder.
   Choose **Process this school**, or use **Import and process schools** in
   the start form. Reference checks run first, followed by indexing and
   recognition. The scanner does not move or modify your original JPEGs.
3. If a smaller test is needed, open **All files / corrections**, expand
   **Optional recognition pilot**, and use **Run pilot sample**. It samples
   unique ordinary photos across the selected input folder and excludes exact
   reference-image copies. Include references for every classroom in the
   folder first. Review the processed photos, explicitly approving or correcting
   their child assignments. The counters show exact assignments, corrections,
   wrong extra assignments and missed assignments among manually confirmed
   results. Unreviewed results have no measured accuracy. Excluded files are not
   treated as known negative identities. These are pilot review counters, not
   independent benchmark scores.
4. When the pilot is satisfactory, click **Run face matching** for all eligible
   JPEGs. SFace caches use a distinct model/pipeline identifier; old FaceNet
   vectors and settings are never silently reused. Only cleared references are used.
5. In **Classrooms**, compare each child's contact sheet against their
   reference. Remove wrong associations with **Not this child**, then approve
   the child or whole classroom. Check **Unsorted images** for the school
   after every run. Use the individual file editor to assign shared photos to
   several children or correct file types. Layouts are matched independently, which
   handles supplementary crops and paired photographs without assuming a
   capture group is a unique child.

Manual assignments, rejected suggestions and approvals survive reruns. Source
changes detected on rescan invalidate that file's approval. Matching uses a
maximum distance and a lead over the runner-up; it does not force every face
onto the roster. Multi-person or unusable reference portraits are reported
instead of automatically taking the largest face. Class selection limits
automatic candidates; manual assignment can use any child in the imported job.

Only explicitly approved files are exported. The export report states how
many files still await review, so a partial approved delivery is visible.

## Explicit sorting reset

Stop the web container before invoking `python -m photo_workflow.reset_sorting`.
Its required `--data` and `--backup` paths must identify the workspace and a new
backup file outside it. The command creates and verifies a complete tar.gz
backup before clearing all indexed assets, suggestions, manual approvals,
recognition caches and print selections. Imported classrooms, orders, package
recipes and portraits (including chosen replacements) are preserved. No
recognition or scan starts automatically afterward. Existing output copies
are outside the data volume and should be archived separately before reuse.

For an explicitly requested completely fresh start, the stopped-container
maintenance command `python -m photo_workflow.reset_workspace --data /data
--backup /backup/new-workspace-backup.tar.gz` verifies a full archive before
clearing all working data, including imported rosters and portraits. Keep
the backup outside the data directory. Clear or archive `.host/` mount records
as well to start with no chosen folders. Models in the image and original
photo folders are not touched. Archive generated output separately if present.

The recognition module is independent of Django so it can later be adopted on
avestudio.ro after the local pilot is accepted. Changing the local engine does
not change or deploy the website's recognition service or stored vectors.

## Sorted files and printed copies

**Sorted output** includes a visual print selector with classroom/name filters
and **Unfinished products only**. Existing print choices are kept. Suitable
ordinary photos receive technical suggestions based on resolution, estimated
print fit, saved face sharpness and face size. Crops that could clip a detected
face are left for explicit choice. These are technical rankings, not an artistic
quality guarantee; JPEGs are never cropped or regenerated. Multiple distinct
calendar/card designs remain an explicit choice.

Across a child's ordinary-photo print products, suggestions prefer different
source photos. The allocator maximises distinct suitable images, balances any
necessary reuse, then considers technical scores. It reserves constrained fits
(for example a square-safe magnet photo) and photos already chosen manually.
Identical JPEG copies count as one image. If suitable alternatives run out, reuse
is shown explicitly. Multiple copies of the same product continue to use one
photo; quantities are never split into different poses automatically.

Open **Choose / compare** to see thumbnails, larger previews, reasons and print
fit warnings. **Use suggestion** or **Apply shown suggestions** saves only the
displayed, still-empty product choices. Applying suggestions never overwrites a
saved choice, approves an identity match, changes quantities or starts export.
Orders, approvals and choices are checked again atomically before saving;
stale previews must be refreshed. A single suitable approved source is ready
automatically. Pending files show **Awaiting approval**, with a shortcut to the
child's classroom review, rather than a misleading empty file selector.

**Prefer group photos for this shared package** is a saved per-record ranking
preference. It favours images containing more than one detected face; it does
not infer family membership or multiply the package quantity. For a shared
B ×1 record, copies continue to follow B ×1. Existing manually chosen print
photos remain selected when this preference changes.

Correct identity matches are kept even when the child did not order that
design. **Classrooms** shows those files under a collapsed **Not ordered**
section. They do not need delivery approval, enter Unsorted again, or enter
Albums, GroupedLayouts or Print. Ordinary photos always remain album candidates.
Unknown package recipes keep their images visible until the recipe is defined.
When resync or a recipe change makes a saved design newly required, its identity
match is retained and delivery approval is requested again for that child.
Shared images follow each child's order and approval separately.

Retro **10×12 cm** and Magnet **7×7 cm** use ordinary photo JPEGs. Select an
approved photo in **Sorted output** when several are available. Retro's white
Polaroid-style margins and the magnet's square finish are handled by the lab;
Photo Desk copies the original JPEG unchanged. The source must have enough
pixels for 300 ppi at the print size. Existing saved recipes receive these source
rules without changing stored reviews; recipes can explicitly override the
source type. New exports apply the order rules; previous output folders remain
unchanged.

In **Match & review → Drag & drop**, unsorted images and children appear side
by side. Filter images by filename/folder or type and children by classroom or
name. Drag an image onto a child's card, or select several images and drag any
selected image to assign them together. **Assign selected** supports touch and
keyboard use. Selection can span pages. Assigned images leave Unsorted and stay
pending; **Review child** opens their classroom for checking and approval. The
same atomic revision checks as **Add photos** reject stale selections rather
than replacing another assignment. Only readable, unassigned images in this
school can be dropped here.

Each child's collapsed row in **Match & review → Classrooms** shows the
print copies required by their package and extras, followed by the number of
added source files of each type. Missing ordered calendars/cards have an amber
border, and the classroom summary counts children missing them. A single JPEG
can supply multiple copies; the file count includes pending assignments and
approval is shown separately. Explicit product source selections are respected.

In **Sorted output**, check the package recipes and choose the approved JPEG
for any product with multiple possibilities. Recipes support arbitrary package
codes from your website; default A/B/C/D/E definitions match the current local
project definitions. Each row defines a product, source file type and copies
per package. Package quantity multiplies the copy count.
Products whose names include a size such as `photo_15x20` also check the source
pixel dimensions for 300 ppi at that centimetre size. An undersized source is
reported as an unresolved print product; it is never enlarged automatically.

If there is exactly one approved file of the required type for a child, it can
be used automatically. Otherwise choose it explicitly. Each product's source
type limits its choices to the correct approved files. Missing sources are
reported; the app does not create JPEGs or assume an unapproved alternative.

Click **Export approved copies** to create a new, immutable batch:

```text
output/<short-job-id>/<short-batch-id>/
  Albums/<school>/<class>/<child>/photo/*.jpg
  GroupedLayouts/<school>/<class>/<child>/<type>/*.jpg
  Print/<product-and-size>/<child>__<class>__<short-ids>__copy-01.jpg
  album-return.json
  output-manifest.json
  README.txt
```

All exported JPEGs are byte-identical to their source, verified by SHA-256.
Folder names are kept short for Windows lab software; manifests retain full
IDs and session information.
The lab's product folders contain JPEGs directly, without school or child
subfolders. For the default recipes these include `calendar_20x30`,
`card_1_15x21`, `card_3_21x15`, `photo_15x20`, `photo_20x30`, `retro_10x12`
and `magnet_7x7`. Retro and magnet files are ordinary source photos for the
lab's finishing process. Filenames retain up to 64 characters of the child's
name and 24 of the classroom, plus identifiers and a copy number. Same-name
children and products shared across packages keep all their ordered copies.
The output manifest records each print's product, source, child and copy number.
Earlier exports retain their original nested layout; export again to use this layout.
There is no rendering, resizing, recompression, DPI rewrite or alteration of
the original JPEGs. Small previews are separate private UI cache files.

If any ordered product lacks a selection or recipe, prints go into
`Print_INCOMPLETE` and the report lists the issues. Do not send that folder as a
complete lab order. A new export after corrections creates a new batch and
does not overwrite previous batches. Use a complete `Print` folder for the lab;
each physical print has its own file, including identical second copies.

## Return digital photos to the website

The return step is also manual and uses your existing authenticated staff
browser session. No website credentials are stored in Photo Desk.

1. In website admin **Classes**, click **Import local workflow**.
2. Choose the exported `album-return.json` and its completed batch folder.
3. Click **Upload to draft delivery**. Only referenced `Albums` JPEGs upload,
   one file at a time, with a 64 MB per-file limit. Repeating the same batch
   skips files already received, so interruption recovery is safe.
4. Open final delivery review. Photos are grouped under their assigned
   children. An optional server face check flags disagreements; repeating the
   same model does not independently prove identity. Correct mistakes in the
   local job and create a new batch rather than publishing a known mistake.
5. Confirm that you reviewed the assignments, then click **Publish to existing
   parent albums**.

Draft uploads have no parent-album photo assignments. Publication creates those
assignments only after the explicit final confirmation, checks that the
children still belong to the recorded classes/permanent identities, and is
idempotent for the same batch. Existing album links and PINs stay in use.
Calendars and cards are excluded from the digital return manifest.

## Verification and development

From the repository root, using its existing development virtual environment:

```powershell
.\venv\Scripts\python.exe -m unittest photo_workflow.tests photo_workflow.test_schools photo_workflow.test_website photo_workflow.test_layout_matching photo_workflow.test_delivery photo_workflow.test_print_choices -v
.\venv\Scripts\python.exe manage.py test schools --settings=photo_workflow.test_settings --noinput
```

The dedicated test settings use an in-memory test database and memory storage.
Fixtures are synthetic identities and solid-colour JPEGs; matching tests use
controlled synthetic vectors. Real model accuracy is deliberately left to the
manual pilot after your website data is ready.

For an empty native preview without Docker:

```powershell
.\venv\Scripts\python.exe -m photo_workflow.server
```

The web app binds to localhost by default. Docker publishes only on
127.0.0.1. Imports and state changes require the app's same-origin token, and
private workspace data is excluded from Git and Docker build contexts.

Future scope: automatic calendar/card generation from reusable templates. The
current workflow deliberately starts from the finished JPEG exports.
