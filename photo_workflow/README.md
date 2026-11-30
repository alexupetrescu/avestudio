# AVE Photo Desk

A local Docker workflow for the JPEGs you already selected and exported. The
website supplies classroom identities, package orders, reference portraits and
compatible saved face vectors. Photo Desk proposes assignments, lets you review
them, and makes sorted, renamed, byte-for-byte copies. Multiple prints become
multiple JPEG files. Card 2 is excluded.

No website connection, import, folder scan, recognition, export, upload or
publication happens automatically. The initial workspace is empty. Real school
data and photos were not imported during implementation or testing.

## Start locally

Start Docker Desktop. From PowerShell:

```powershell
Set-Location D:\Web\avestudio\photo_workflow
.\start.ps1
```

Open <http://127.0.0.1:8787>. The default input is an empty `input` folder next to
this README. To use your delivery folder when ready, edit the local `.env`:

```dotenv
WORKFLOW_INPUT_DIR=D:/Poze/Craciun 2026/Waldorf/Delivery
WORKFLOW_OUTPUT_DIR=./output
```

Run `start.ps1` again after changing mounts. The input is mounted **read-only**.
Selecting a mount does not start scanning. The browser's folder picker browses
inside that mount; use `.` for the mounted delivery folder itself.

CPU is the default, with four processing threads and container limits of six
CPUs and 6 GiB RAM. Adjust these in `.env` if needed. One processing operation
runs at a time. Pause finishes the current file; a restarted app leaves
interrupted operations paused. Completed face detections are cached locally.

For NVIDIA GPU processing with Docker Desktop's WSL2 backend:

```powershell
.\start.ps1 -Gpu
```

The GPU override installs the matching CUDA PyTorch build and reserves one GPU.
It requires working NVIDIA passthrough. CPU mode remains available in Job
settings. GPU throughput and recognition accuracy need validation on the first
user-run pilot; the implementation tests use synthetic fixtures and no real
children's photos. First matching use downloads the FaceNet weights into the
persistent model cache; subsequent use can work offline.

Stop the app without deleting workspace data:

```powershell
docker compose -f compose.yaml stop
```

Do not use `down -v` unless you intend to remove imported jobs, references,
review decisions and the model cache. Output JPEGs remain in the output mount.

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
3. Save `avestudio-face-job.zip`. In Photo Desk, click **Import website export**
   and choose that file.

Export requires staff access plus view/change permissions for classes,
children and reference portraits. It includes stable child/session IDs, order
quantities, package definitions, reference image bytes and existing compatible
512-dimensional face vectors. PINs, teacher contact details and website/storage
credentials are omitted. No missing vectors are calculated during export.
References from explicitly linked permanent child identities can be reused
across sessions. Missing references appear as notices; a later export is a new,
separate snapshot, so existing reviewed jobs are not silently overwritten.

An explicit management-command alternative is available on a machine running
the website backend:

```text
python manage.py export_face_job --class CLASS_UUID --class ANOTHER_CLASS_UUID --output face-job.zip
```

It refuses to overwrite an existing ZIP. This command is provided for later
manual use; the local Docker app does not invoke SSH or require server keys.

## Match and review

1. Select the classes to compare, select an input folder, then **Scan JPEG
   folder**. The scanner hashes and indexes existing JPEGs; it does not move
   or modify them.
2. Click **Run face matching**. The model is the website's MTCNN / Inception
   Resnet V1 trained on VGGFace2. Cached vectors must use that exact model and
   normalization. References without vectors are processed locally only now.
3. Review each proposed assignment against the reference portrait. Assign
   several children to shared photos where appropriate. Approve, exclude, or
   keep a file for review. Layouts are matched independently as well, which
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

## Sorted files and printed copies

In **Sorted output**, check the package recipes and choose the approved JPEG
for any product with multiple possibilities. Recipes support arbitrary package
codes from your website; default A/B/C/D/E definitions match the current local
project definitions. Each row defines a product, source file type and copies
per package. Package quantity multiplies the copy count.
Products whose names include a size such as `photo_15x20` also check the source
pixel dimensions for 300 ppi at that centimetre size. An undersized source is
reported as an unresolved print product; it is never enlarged automatically.

If there is exactly one approved file of the required type for a child, it can
be used automatically. Otherwise choose it explicitly. Extras may use a photo
JPEG through an explicit selection. Missing retro/extra layouts are reported;
the app does not create them or assume an unapproved alternative.

Click **Export approved copies** to create a new, immutable batch:

```text
output/<short-job-id>/<short-batch-id>/
  Albums/<school>/<class>/<child>/photo/*.jpg
  GroupedLayouts/<school>/<class>/<child>/<type>/*.jpg
  Print/<product>/<school>/<class>/<child>/*__copy-01.jpg
  album-return.json
  output-manifest.json
  README.txt
```

All exported JPEGs are byte-identical to their source, verified by SHA-256.
Folder names are kept short for Windows lab software; manifests retain full
IDs and session information.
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
.\venv\Scripts\python.exe -m unittest photo_workflow.tests -v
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
