// Calls the local server, which talks to a model on this computer. Task text only.

async function post(path, body) {
  let response;
  try {
    response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error("The divvy server is not answering. Is it still running?");
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || "Local AI request failed");
  return payload;
}

const target = ({ provider, port }) => ({ provider, port: port || null });

export const aiStatus = (ai) => post("/api/ai/status", target(ai));

export const aiAssist = (ai, action, { title, notes }) =>
  post("/api/ai/assist", { ...target(ai), model: ai.model, action, title, notes });
