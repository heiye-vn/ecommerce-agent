import { readApi, readShop, type ApiAuthProps, type ShopReadProps } from "../auth"

export class ApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = "ApiError"
    this.status = status
    this.code = code
  }
}

async function parseApiError(response: Response): Promise<ApiError> {
  let code = `HTTP_${response.status}`
  let message = "请求失败，请稍后重试。"
  try {
    const body = (await response.json()) as { code?: string; message?: string; detail?: string }
    if (body.code) code = body.code
    if (body.message) message = body.message
    else if (typeof body.detail === "string") message = body.detail
  } catch {
    // 非 JSON 响应沿用默认兜底信息
  }
  return new ApiError(response.status, code, message)
}

export async function fetchShopJson<Data>(
  resource: string,
  auth: ShopReadProps,
  options?: {
    signal?: AbortSignal
    payload?: object
    idempotencyKey?: string
    method?: "GET" | "POST" | "PATCH" | "DELETE"
  },
): Promise<Data> {
  const response = await readShop(
    resource,
    auth,
    options?.signal,
    options?.payload,
    options?.idempotencyKey || options?.method
      ? {
          ...(options.idempotencyKey && { idempotencyKey: options.idempotencyKey }),
          ...(options.method && { method: options.method }),
        }
      : undefined,
  )
  if (!response) {
    throw new ApiError(403, "SHOP_ACCESS_DENIED", "当前店铺授权已变更。")
  }
  if (!response.ok) {
    throw await parseApiError(response)
  }
  return (await response.json()) as Data
}

export async function fetchApiJson<Data>(
  path: string,
  auth: ApiAuthProps,
  options?: {
    method?: "GET" | "POST" | "PATCH" | "DELETE"
    payload?: object
    signal?: AbortSignal
  },
): Promise<Data> {
  const response = await readApi(path, auth, options)
  if (!response) {
    throw new ApiError(401, "AUTH_SESSION_EXPIRED", "登录状态已失效，请重新登录。")
  }
  if (!response.ok) {
    throw await parseApiError(response)
  }
  return (await response.json()) as Data
}

export type AgentStreamStep = {
  step: string
  title: string
  detail?: string
  tool_name?: string
  status: "running" | "done" | "error"
}

export async function streamShopAgentQuery<AnswerData>(
  auth: ShopReadProps,
  options: {
    signal?: AbortSignal
    payload: object
    onStep?: (step: AgentStreamStep) => void
    onDelta?: (chunk: string) => void
  },
): Promise<AnswerData> {
  const response = await readShop("agent/query/stream", auth, options.signal, options.payload, {
    accept: "text/event-stream, application/json",
  })
  if (!response) {
    throw new ApiError(403, "SHOP_ACCESS_DENIED", "当前店铺授权已变更。")
  }
  if (!response.ok) {
    throw await parseApiError(response)
  }

  const contentType = response.headers.get("content-type") ?? ""
  if (!contentType.includes("text/event-stream") || !response.body) {
    return (await response.json()) as AnswerData
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ""
  let finalAnswer: AnswerData | null = null

  const processFrame = (frame: string) => {
    const lines = frame.split(/\r?\n/)
    let eventName = "message"
    const dataLines: string[] = []
    for (const line of lines) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim()
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim())
      }
    }
    if (dataLines.length === 0) return
    const raw = dataLines.join("\n")
    const parsed = JSON.parse(raw) as Record<string, unknown>
    if (eventName === "step" && options.onStep) {
      options.onStep(parsed as unknown as AgentStreamStep)
    } else if (eventName === "delta" && options.onDelta && typeof parsed.text === "string") {
      options.onDelta(parsed.text)
    } else if (eventName === "final") {
      finalAnswer = parsed as unknown as AnswerData
    } else if (eventName === "error") {
      const code = typeof parsed.code === "string" ? parsed.code : "MODEL_UNAVAILABLE"
      const msg = typeof parsed.message === "string" ? parsed.message : "模型服务暂时不可用，请稍后重试。"
      throw new ApiError(503, code, msg)
    }
  }

  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let boundary = buffer.indexOf("\n\n")
    while (boundary !== -1) {
      const frame = buffer.slice(0, boundary)
      buffer = buffer.slice(boundary + 2)
      if (frame.trim()) processFrame(frame)
      boundary = buffer.indexOf("\n\n")
    }
  }

  buffer += decoder.decode()
  if (buffer.trim()) {
    processFrame(buffer)
  }
  if (finalAnswer === null) {
    throw new ApiError(502, "EMPTY_STREAM_RESULT", "流式回答未返回完整结果，请重试。")
  }
  return finalAnswer
}
