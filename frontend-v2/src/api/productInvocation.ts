import apiClient from './client'

export interface ProductAction {
  action: string
  product_id?: string
  label: string
  group: string
  method: string
  endpoint: string
  path_params: string[]
  danger: boolean
  note: string
  requires_auth: boolean
}

export interface InvocationResult {
  product_id: string
  action: string
  endpoint: string
  method: string
  status: string
  status_code?: number | null
  latency_ms?: number | null
  response_summary?: unknown
  error_message?: string | null
  invoked_by?: string
  created_at?: string
}

export function listProductActions(productId: string) {
  return apiClient
    .get<{ actions: ProductAction[] }>('/api/v2/product-invocation/actions', { params: { product_id: productId } })
    .then(response => response.data.actions)
}

export function invokeProductAction(payload: {
  product_id: string
  action: string
  params?: Record<string, string>
  payload?: Record<string, unknown>
}) {
  return apiClient
    .post<{ invocation: InvocationResult }>('/api/v2/product-invocation/invoke', payload)
    .then(response => response.data.invocation)
}
