export async function api(path, {method = "GET", data, signal} = {}) {
  let response;
  try {
    response = await fetch("/api/v1" + path, {
      method, signal, credentials: "same-origin",
      headers: data ? {"Content-Type": "application/json"} : {},
      body: data ? JSON.stringify(data) : undefined,
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new Error("Нет связи с сервером. Проверьте подключение и повторите попытку.");
  }
  if (response.status === 204) return null;
  const body = await response.json().catch(() => null);
  if (!response.ok || !body) {
    const error = new Error(body?.error?.message || "Сервер вернул некорректный ответ.");
    error.status = response.status;
    error.field = body?.error?.field;
    error.requestId = response.headers.get("X-Request-ID");
    throw error;
  }
  return body;
}

export function errorMessage(error) {
  return error.message + (error.status >= 500 && error.requestId ? " Запрос " + error.requestId + "." : "");
}
