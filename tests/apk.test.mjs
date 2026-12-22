// Installing APK files, against a stand-in for the device's package installer.
import { build } from "esbuild";
const out = await build({ entryPoints: ["src/viewer/apk.js"], bundle: true, format: "esm", write: false });
const { install, whyNot } = await import(`data:text/javascript;base64,${Buffer.from(out.outputFiles[0].text).toString("base64")}`);

let failed = 0;
const is = (what, got, want) => { if (JSON.stringify(got) !== JSON.stringify(want)) { failed++; console.log(`FAIL ${what}: got ${JSON.stringify(got)}, expected ${JSON.stringify(want)}`); } };
const fails = async (what, run, re) => { try { await run(); is(what, "no error", String(re)); } catch (e) { is(what, re.test(e.message) || e.message, true); } };
const apk = (name, size = 200_000, head = "PK") => new File([head, new Uint8Array(size - head.length)], name);

// answers: what each command says; give up after so many bytes of a file, as Android does when it refuses early.
function device({ create = "Success: created install session [77]\n", write = "Success: streamed\n", commit = "Success\n", giveUpAt = Infinity } = {}) {
  const log = [], got = [];
  return { log, got, subprocess: { noneProtocol: {
    async spawnWaitText(cmd) { log.push(cmd.slice(2).join(" ")); return cmd.includes("install-create") ? create : cmd.includes("install-commit") ? commit : "Success\n"; },
    async spawn(cmd) {
      log.push(cmd.slice(2).join(" "));
      const want = Number(cmd[cmd.indexOf("-S") + 1]);
      let n = 0, say;
      const output = new ReadableStream({ start(c) { say = () => { c.enqueue(new TextEncoder().encode(write)); c.close(); }; } });
      const stdin = new WritableStream({ write(part) { n += part.length; if (n >= giveUpAt) { say(); throw new Error("adb relay closed"); } if (n === want) { got.push(n); say(); } } });
      return { stdin, output };
    },
  } } };
}

let d = device(), seen = [];
await install(d, [apk("a.apk")], (x) => seen.push(x));
is("one file", d.log, ["install-create -r -S 200000", "install-write -S 200000 77 0.apk -", "install-commit 77"]);
is("all of it arrives", d.got, [200000]);
is("progress ends at 1", [seen.at(-1), seen.every((x, i) => !i || x > seen[i - 1])], [1, true]);
d = device();
await install(d, [apk("base.apk", 70_000), apk("split config; rm.apk", 5)]);
is("the parts of one app, under names of our own", d.log.slice(0, 3), ["install-create -r -S 70005", "install-write -S 70000 77 0.apk -", "install-write -S 5 77 1.apk -"]);
d = device({ commit: "Failure [INSTALL_FAILED_NO_MATCHING_ABIS: Failed to extract native libraries, res=-113]\n" });
await fails("made for Intel", () => install(d, [apk("x.apk")]), /ARM \(arm64-v8a\).*INSTALL_FAILED_NO_MATCHING_ABIS/);
is("nothing is left behind", d.log.at(-1), "install-abandon 77");
d = device({ write: "Error: failed to write\nINSTALL_FAILED_INSUFFICIENT_STORAGE\n", giveUpAt: 100_000 });
await fails("Android gives up in the middle", () => install(d, [apk("big.apk", 1_000_000)]), /enough free storage/);
for (const at of [0.3, 1]) {   // in the middle, and with everything sent but not installed yet
  const stop = new AbortController();
  d = device();
  await fails(`cancelled at ${at}`, () => install(d, [apk("big.apk", 1_000_000)], (x) => { if (x >= at) stop.abort(new Error("Cancelled.")); }, stop.signal), /Cancelled/);
  is(`cancelled at ${at}: not installed`, [d.log.at(-1), d.log.some((x) => x.startsWith("install-commit"))], ["install-abandon 77", false]);
}
// The file goes away in the middle, and Android waits for the rest of it for ever.
d = device();
const gone = apk("gone.apk", 200_000), slice = gone.slice.bind(gone);
gone.slice = (from, to) => (from < 100_000 ? slice(from, to) : { arrayBuffer: async () => { throw new Error("it could not be read"); } });
await fails("a file that can't be read to its end", () => install(d, [gone]), /broke off: it could not be read/);
is("nothing of it is left behind", d.log.at(-1), "install-abandon 77");
await fails("no session", () => install(device({ create: "Failure [INSTALL_FAILED_USER_RESTRICTED]\n" }), [apk("x.apk")]), /policy/);
for (const [name, file, re] of [["a bundle", apk("app.xapk"), /Unpack it/], ["not an app", apk("notes.pdf"), /isn't an APK/], ["a web page saved as .apk", apk("x.apk", 50, "<html>"), /named like one/]]) {
  d = device();
  await fails(name, () => install(d, [file]), re);
  is(`${name}: nothing is sent`, d.log, []);
}
await fails("no file", () => install(device(), []), /Choose/);
is("an unknown answer is shown", whyNot("something odd\n"), "Android didn't install it. It said: something odd");
console.log(failed ? `${failed} failed` : "all passed");
process.exit(failed ? 1 : 0);
