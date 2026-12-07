import {spawn} from "node:child_process";

const api = spawn(process.env.PYTHON || "python", [
  "-B", "-m", "server.app", "--mock", "--port", "8764", "--origin", "http://127.0.0.1:5173",
], {stdio: "inherit"});
const vite = spawn(process.execPath, ["node_modules/vite/bin/vite.js"], {stdio: "inherit"});
const children = [api, vite];
let stopping = false;

function stop(code) {
  if (stopping) return;
  stopping = true;
  process.exitCode = code;
  children.forEach(child => { if (child.exitCode == null) child.kill(); });
}

for (const child of children) {
  child.on("error", error => {
    console.error("Could not start the development server.", error.message);
    stop(1);
  });
  child.on("exit", code => stop(code ?? 1));
}
for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal, () => stop(0));
