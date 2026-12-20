export async function request(path, options = {}) {
  const canRetry = !options.method || options.method === "GET";
  let response;
  for (let attempt = 0; attempt < (canRetry ? 2 : 1); attempt++) {
    try {
      response = await fetch(path, {cache: "no-store", ...options});
      if (!canRetry || attempt || ![408, 429, 502, 503, 504].includes(response.status)) break;
    } catch (error) {
      if (options.signal?.aborted || error.name !== "TypeError") throw error;
      if (!canRetry || attempt) {
        const message = canRetry ? "连接中断，重启 start.bat。" : "连接中断，重载重试。";
        throw Object.assign(new Error(message, {cause: error}), {code: "connection"});
      }
    }
    await new Promise((resolve) => setTimeout(resolve, 240));
    options.signal?.throwIfAborted();
  }
  if (response.ok) return response;
  const {message, error, ...details} = await response.json().catch(() => null) || {};
  throw Object.assign(new Error(message || error || `HTTP ${response.status}`), details);
}

export async function api(path, body, options = {}) {
  const response = await request(path, body === undefined ? options : {
    ...options,
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body),
  });
  return response.json().catch(() => {
    throw new Error("响应无效，重启 start.bat。");
  });
}
