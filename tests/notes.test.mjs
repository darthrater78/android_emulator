// Release notes on the Updates screen (src/webui/common.js), with a stand-in for the page's elements.
import { readFileSync } from "node:fs";

const src = readFileSync(new URL("../src/webui/common.js", import.meta.url), "utf8");
const code = src.slice(src.indexOf("function noteText"), src.indexOf("function updateAppCard"));
class Node { constructor(tag, props) { this.tag = tag; this.props = props; this.kids = []; } append(...k) { this.kids.push(...k); } }
const el = (tag, props = {}, ...kids) => { const n = new Node(tag, props); n.append(...kids.flat()); return n; };
const show = (n) => (typeof n === "string" ? n : `<${n.tag}${n.props.href ? " " + n.props.href : ""}>${n.kids.map(show).join("")}</${n.tag}>`);
const releaseNotes = new Function("el", `${code}; return releaseNotes;`)(el);
let bad = 0;
const is = (name, markdown, want) => {
  const got = releaseNotes(markdown).map(show).join("");
  console.log(got === want ? "ok  " : "FAIL", name, got === want ? "" : `\n  got  ${got}\n  want ${want}`);
  if (got !== want) bad++;
};

is("headings and lists", "### Fixed\r\n- **A lock:** see `x=1`\n  goes on\n- two\n\nText\nmore", "<h4>Fixed</h4><ul><li><strong>A lock:</strong> see <code>x=1</code> goes on</li><li>two</li></ul><p>Text more</p>");
is("https links only", "[a](https://a.example/x) [b](javascript:alert(1)) [c](README.md#c)", "<p><a https://a.example/x>a</a> b) c</p>");
is("HTML stays text", "<img src=x onerror=alert(1)>", "<p><img src=x onerror=alert(1)></p>");
is("nothing", "", "");
if (bad) process.exit(1);
console.log("all passed");
