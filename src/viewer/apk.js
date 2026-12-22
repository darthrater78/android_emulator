// Installs apps from APK files on the person's own computer. The files go through the same connection as the screen,
// straight into Android's installer: nothing is stored on the Mac or kept on the device.
const CHUNK = 65536;
const GRACE = 3000;   // ms Android gets to say why, when a file can't be sent to the end
const REASONS = [
  [/NO_MATCHING_ABIS/, "It is made for another kind of processor. These devices need an ARM (arm64-v8a) version."],
  [/MISSING_SPLIT/, "It is only one part of an app that comes in several APK files. Choose all of them together."],
  [/UPDATE_INCOMPATIBLE|SHARED_USER_INCOMPATIBLE/, "The app is already there from another source, such as the Play Store. Remove that one first."],
  [/VERSION_DOWNGRADE/, "A newer version of the app is already there. Remove that one first."],
  [/OLDER_SDK/, "It needs a newer version of Android than this device has."],
  [/DEPRECATED_SDK_VERSION/, "It was made for a version of Android too old for this device."],
  [/INSUFFICIENT_STORAGE/, "The device doesn't have enough free storage."],
  [/NO_CERTIFICATES|BAD_SIGNATURE|INCONSISTENT_CERTIFICATES/, "It isn't signed, or its parts are signed by different makers."],
  [/NOT_APK|INVALID_APK|PARSE_FAILED|Failed to parse/, "Android can't read it as an app. The file may be damaged."],
  [/VERIFICATION|USER_RESTRICTED|ABORTED/, "Android refused it, for example because Play Protect or a company policy blocks it."],
];

export function whyNot(said) {
  const code = /INSTALL_[A-Z_]+/.exec(said)?.[0];
  const known = REASONS.find(([re]) => re.test(said))?.[1];
  return `${known || "Android didn't install it."}${code ? ` (${code})` : known ? "" : ` It said: ${said.trim().slice(0, 200) || "nothing"}`}`;
}

export async function checkFiles(files) {
  if (!files.length) throw new Error("Choose an APK file.");
  for (const f of files) {
    if (/\.(xapk|apks|apkm)$/i.test(f.name)) throw new Error(`${f.name} is a package of several files. Unpack it (it is a zip), then choose all the .apk files in it together.`);
    if (!/\.apk$/i.test(f.name)) throw new Error(`${f.name} isn't an APK file.`);
    const [p, k] = new Uint8Array(await f.slice(0, 2).arrayBuffer());
    if (p !== 0x50 || k !== 0x4b) throw new Error(`${f.name} isn't an APK file, although it is named like one. The download may have failed.`);
  }
}

async function text(stream) {
  const decoder = new TextDecoder(), reader = stream.getReader();
  let out = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return out;
    out += decoder.decode(value, { stream: true });
  }
}

async function send(file, writer, sent, signal) {
  for (let at = 0; at < file.size; at += CHUNK) {
    signal?.throwIfAborted();
    const part = new Uint8Array(await file.slice(at, at + CHUNK).arrayBuffer());
    await writer.write(part);
    sent(part.length);
  }
}

// To a Chromebook's Android there is no adb: the files go through the manager, one after another in one request.
export async function upload(name, files, onProgress = () => {}, signal = undefined) {
  await checkFiles(files);
  signal?.throwIfAborted();
  const { status, said } = await new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();   // unlike fetch, it tells how much was sent
    x.open("POST", `/api/apk?name=${encodeURIComponent(name)}&sizes=${files.map((f) => f.size).join(",")}`);
    x.setRequestHeader("X-Requested-With", "aemu");
    x.setRequestHeader("Content-Type", "application/octet-stream");
    x.upload.onprogress = (e) => { if (e.total) onProgress(e.loaded / e.total); };
    x.onload = () => { let said; try { said = JSON.parse(x.responseText).error; } catch { said = ""; } resolve({ status: x.status, said }); };
    x.onerror = () => reject(new Error("The connection to the manager broke off."));
    x.onabort = () => reject(signal?.reason ?? new Error("Cancelled."));
    signal?.addEventListener("abort", () => x.abort(), { once: true });
    x.send(new Blob(files));
  });
  if (status === 200) return;
  throw new Error(status === 401 ? "Signed out: reload this page." : /INSTALL_|Failure|Failed to parse/.test(said) ? whyNot(said) : said || `The manager answered ${status}.`);
}

// Several files are the parts of one app. onProgress(0 to 1). An aborted signal stops it, until Android has all of it.
export async function install(adb, files, onProgress = () => {}, signal = undefined) {
  await checkFiles(files);
  const cancelled = new Promise((_, no) => { signal?.addEventListener("abort", () => no(signal.reason), { once: true }); });
  cancelled.catch(() => {});
  signal?.throwIfAborted();
  const shell = adb.subprocess.noneProtocol, total = files.reduce((n, f) => n + f.size, 0);
  const pm = (...args) => shell.spawnWaitText(["cmd", "package", ...args]);
  const made = await pm("install-create", "-r", "-S", String(total));
  const session = /\[(\d+)\]/.exec(made)?.[1];
  if (!session) throw new Error(whyNot(made));
  try {
    let done = 0;
    for (const [i, file] of files.entries()) {
      const process = await shell.spawn(["cmd", "package", "install-write", "-S", String(file.size), session, `${i}.apk`, "-"]);
      const answer = text(process.output);
      // Android may give up in the middle: then its answer says why, not the broken connection.
      const sending = send(file, process.stdin.getWriter(), (n) => { done += n; onProgress(done / total); }, signal);
      let broke = null;
      const sent = sending.then(() => answer, (e) => { broke = e; return Promise.race([answer, new Promise((done) => { setTimeout(done, GRACE, ""); })]); });
      const said = await Promise.race([cancelled, answer, sent]);
      if (broke && !said.trim()) throw new Error(`The connection or the file broke off: ${broke.message}`);
      if (!/^Success/.test(said)) throw new Error(whyNot(said));
    }
    signal?.throwIfAborted();
    const said = await pm("install-commit", session);
    if (!/^Success/.test(said)) throw new Error(whyNot(said));
  } catch (e) {
    await pm("install-abandon", session).catch(() => {});
    throw e;
  }
}
