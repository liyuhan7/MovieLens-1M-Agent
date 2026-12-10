import readline from "node:readline";
import vm from "node:vm";
import { stripTypeScriptTypes } from "node:module";

function send(msg) {
  process.stdout.write(JSON.stringify(msg) + "\n");
}

function stripMarkdownFence(raw) {
  const trimmed = String(raw || "").trim();
  const match = trimmed.match(/^```(?:ts|typescript|js|javascript)?\s*\r?\n([\s\S]*?)\r?\n```$/i);
  return match ? match[1] : trimmed;
}

function safeSerialize(value) {
  try {
    return JSON.parse(
      JSON.stringify(value, (_key, v) => {
        if (typeof v === "bigint") return Number(v);
        if (typeof v === "number" && !Number.isFinite(v)) return String(v);
        if (v instanceof Error) {
          return { name: v.name, message: v.message, code: v.code, toolName: v.toolName };
        }
        return v;
      })
    );
  } catch {
    return String(value);
  }
}

class ToolCallError extends Error {
  constructor(toolName, code, message) {
    super(message || `Tool ${toolName} failed`);
    this.name = "ToolCallError";
    this.toolName = toolName;
    this.code = code || "TOOL_ERROR";
  }
}

let nextCallId = 1;
const pending = new Map();
let started = false;

const rl = readline.createInterface({
  input: process.stdin,
  crlfDelay: Infinity,
});

function createToolProxy(toolNames) {
  const api = Object.create(null);
  for (const name of toolNames) {
    api[name] = (args = {}) =>
      new Promise((resolve, reject) => {
        const callId = nextCallId++;
        pending.set(callId, { resolve, reject, name });
        send({
          type: "tool_call",
          callId,
          name,
          args: safeSerialize(args ?? {}),
        });
      });
  }
  return Object.freeze(api);
}

async function executeProgram(code, toolNames) {
  const inspected = [];
  const logs = [];

  const cleanedCode = stripMarkdownFence(code);
  const wrappedTs = `async function __ptc_main__() {\n${cleanedCode}\n}\n__ptc_main__();`;

  let compiledJs;
  try {
    compiledJs = stripTypeScriptTypes(wrappedTs, { mode: "transform" });
  } catch (err) {
    send({
      type: "done",
      ok: false,
      error: `TypeScript 语法解析失败: ${err?.message || String(err)}`,
      inspected: [],
      logs: [],
    });
    process.exit(0);
    return;
  }

  const tools = createToolProxy(toolNames);
  const sandbox = {
    tools,
    ToolCallError,
    inspect: (...values) => {
      for (const v of values) {
        inspected.push(safeSerialize(v));
      }
    },
    console: Object.freeze({
      log: (...args) => logs.push(args.map((a) => (typeof a === "string" ? a : JSON.stringify(safeSerialize(a)))).join(" ")),
      info: (...args) => logs.push(args.map((a) => (typeof a === "string" ? a : JSON.stringify(safeSerialize(a)))).join(" ")),
      warn: (...args) => logs.push("[WARN] " + args.map((a) => (typeof a === "string" ? a : JSON.stringify(safeSerialize(a)))).join(" ")),
      error: (...args) => logs.push("[ERROR] " + args.map((a) => (typeof a === "string" ? a : JSON.stringify(safeSerialize(a)))).join(" ")),
    }),
    Promise,
    Object,
    Array,
    Map,
    Set,
    WeakMap,
    WeakSet,
    Number,
    String,
    Boolean,
    Symbol,
    BigInt,
    Math,
    JSON,
    Date,
    RegExp,
    Error,
    TypeError,
    RangeError,
    SyntaxError,
    parseInt,
    parseFloat,
    isNaN,
    isFinite,
    encodeURIComponent,
    decodeURIComponent,
  };

  try {
    const context = vm.createContext(sandbox);
    const script = new vm.Script(compiledJs, { filename: "ptc_program.ts" });
    const resultPromise = script.runInContext(context, { timeout: 15000 });
    const returnValue = await resultPromise;
    send({
      type: "done",
      ok: true,
      returnValue: returnValue === undefined ? null : safeSerialize(returnValue),
      inspected,
      logs,
    });
  } catch (err) {
    send({
      type: "done",
      ok: false,
      error: err instanceof Error ? `${err.name}: ${err.message}` : String(err),
      inspected,
      logs,
    });
  }
  process.exit(0);
}

rl.on("line", (line) => {
  const trimmed = line.trim();
  if (!trimmed) return;
  let msg;
  try {
    msg = JSON.parse(trimmed);
  } catch {
    return;
  }

  if (msg.type === "exec" && !started) {
    started = true;
    executeProgram(msg.code, Array.isArray(msg.toolNames) ? msg.toolNames : []);
    return;
  }

  if (msg.type === "tool_result") {
    const entry = pending.get(msg.callId);
    if (!entry) return;
    pending.delete(msg.callId);
    if (msg.ok) {
      entry.resolve(msg.result);
    } else {
      entry.reject(new ToolCallError(entry.name, msg.code || "TOOL_ERROR", msg.error || "工具调用失败"));
    }
  }
});
