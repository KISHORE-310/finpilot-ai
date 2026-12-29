import {
  Account,
  AlertResponse,
  AlertSummary,
  AnalyticsOverviewResponse,
  AnomalyResponse,
  Budget,
  BudgetAnalyticsResponse,
  CashFlowResponse,
  Category,
  Expense,
  FinancialHealthResponse,
  Goal,
  GoalAnalyticsResponse,
  ImportExecuteResponse,
  ImportPreviewResponse,
  Income,
  IncomeAnalyticsResponse,
  InsightsResponse,
  Investment,
  InvestmentAnalyticsResponse,
  InvestmentTransaction,
  LargestTransactionsResponse,
  MerchantSpendingResponse,
  NetWorthAnalyticsResponse,
  NetWorthSnapshotPoint,
  PaginatedTransactions,
  RecurringAnalysisResponse,
  RecurringTransaction,
  SpendingBreakdownResponse,
  Transaction,
  User,
  ChatRequest,
  ChatResponse,
  ConversationResponse,
  MessageItemResponse,
  AIHealthResponse,
  TaxCalculatorRequest,
  TaxCalculatorResponse,
  FIRECalculatorRequest,
  FIRECalculatorResponse,
  LoanPrepaymentRequest,
  LoanPrepaymentResponse,
} from '@/types';

const RAW_BASE_URL = (process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000').replace(/\/+$/, '');
const BASE_ORIGIN = RAW_BASE_URL.replace(/\/api(\/v1)?$/, '');

export class ApiClient {
  private getHeaders(): HeadersInit {
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
    };
    if (typeof window !== 'undefined') {
      const token = localStorage.getItem('finpilot_token') || localStorage.getItem('token');
      if (token) {
        headers['Authorization'] = `Bearer ${token}`;
      }
    }
    return headers;
  }

  async request<T>(endpoint: string, options: RequestInit = {}): Promise<T> {
    let cleanEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
    if (cleanEndpoint.startsWith('/api/v1')) {
      cleanEndpoint = cleanEndpoint.slice('/api/v1'.length);
    } else if (cleanEndpoint.startsWith('/api')) {
      cleanEndpoint = cleanEndpoint.slice('/api'.length);
    }
    if (!cleanEndpoint.startsWith('/')) {
      cleanEndpoint = `/${cleanEndpoint}`;
    }

    const path = cleanEndpoint === '/health' ? '/health' : `/api/v1${cleanEndpoint}`;
    const url = `${BASE_ORIGIN}${path}`;

    const mergedHeaders = new Headers(this.getHeaders());
    if (options.headers) {
      new Headers(options.headers).forEach((value, key) => {
        mergedHeaders.set(key, value);
      });
    }

    if (options.body instanceof FormData) {
      mergedHeaders.delete('Content-Type');
    }

    const response = await fetch(url, {
      ...options,
      headers: mergedHeaders,
    });

    if (response.status === 401) {
      if (typeof window !== 'undefined' && !window.location.pathname.includes('/login')) {
        localStorage.removeItem('finpilot_token');
        localStorage.removeItem('token');
        localStorage.removeItem('finpilot_user');
        window.location.href = '/login';
      }
      throw new Error('Session expired. Please sign in again.');
    }

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({ detail: 'An unexpected error occurred' }));
      throw new Error(errorData.detail || `Request failed with status ${response.status}`);
    }

    if (response.status === 204) {
      return null as T;
    }

    return response.json();
  }

  get<T>(endpoint: string) {
    return this.request<T>(endpoint, { method: 'GET' });
  }

  post<T>(endpoint: string, body?: any) {
    return this.request<T>(endpoint, {
      method: 'POST',
      body: body instanceof FormData ? body : (body !== undefined ? JSON.stringify(body) : undefined),
    });
  }

  put<T>(endpoint: string, body?: any) {
    return this.request<T>(endpoint, {
      method: 'PUT',
      body: body instanceof FormData ? body : (body !== undefined ? JSON.stringify(body) : undefined),
    });
  }

  patch<T>(endpoint: string, body?: any) {
    return this.request<T>(endpoint, {
      method: 'PATCH',
      body: body instanceof FormData ? body : (body !== undefined ? JSON.stringify(body) : undefined),
    });
  }

  delete<T>(endpoint: string) {
    return this.request<T>(endpoint, { method: 'DELETE' });
  }

  // ──────────────────────────────────────────────
  // Phase 2 Analytics Helper Methods
  // ──────────────────────────────────────────────
  analytics = {
    getOverview: (period = 'this_month', startDate?: string, endDate?: string) => {
      let q = `/analytics/overview?period=${period}`;
      if (startDate) q += `&start_date=${startDate}`;
      if (endDate) q += `&end_date=${endDate}`;
      return this.get<AnalyticsOverviewResponse>(q);
    },
    getCashFlow: (period = 'this_month', granularity = 'monthly', startDate?: string, endDate?: string) => {
      let q = `/analytics/cash-flow?period=${period}&granularity=${granularity}`;
      if (startDate) q += `&start_date=${startDate}`;
      if (endDate) q += `&end_date=${endDate}`;
      return this.get<CashFlowResponse>(q);
    },
    getSpendingCategories: (period = 'this_month', startDate?: string, endDate?: string) => {
      let q = `/analytics/spending/categories?period=${period}`;
      if (startDate) q += `&start_date=${startDate}`;
      if (endDate) q += `&end_date=${endDate}`;
      return this.get<SpendingBreakdownResponse>(q);
    },
    getTopMerchants: (period = 'this_month', limit = 10, startDate?: string, endDate?: string) => {
      let q = `/analytics/spending/merchants?period=${period}&limit=${limit}`;
      if (startDate) q += `&start_date=${startDate}`;
      if (endDate) q += `&end_date=${endDate}`;
      return this.get<MerchantSpendingResponse>(q);
    },
    getLargestTransactions: (period = 'this_month', limit = 10, startDate?: string, endDate?: string) => {
      let q = `/analytics/spending/largest?period=${period}&limit=${limit}`;
      if (startDate) q += `&start_date=${startDate}`;
      if (endDate) q += `&end_date=${endDate}`;
      return this.get<LargestTransactionsResponse>(q);
    },
    getRecurringAnalysis: () => this.get<RecurringAnalysisResponse>('/analytics/spending/recurring'),
    getBudgets: (period = 'this_month', startDate?: string, endDate?: string) => {
      let q = `/analytics/budgets?period=${period}`;
      if (startDate) q += `&start_date=${startDate}`;
      if (endDate) q += `&end_date=${endDate}`;
      return this.get<BudgetAnalyticsResponse>(q);
    },
    getGoals: () => this.get<GoalAnalyticsResponse>('/analytics/goals'),
    getIncome: (period = 'this_month', startDate?: string, endDate?: string) => {
      let q = `/analytics/income?period=${period}`;
      if (startDate) q += `&start_date=${startDate}`;
      if (endDate) q += `&end_date=${endDate}`;
      return this.get<IncomeAnalyticsResponse>(q);
    },
    getInvestments: () => this.get<InvestmentAnalyticsResponse>('/analytics/investments'),
    getNetWorth: () => this.get<NetWorthAnalyticsResponse>('/analytics/net-worth'),
    createNetWorthSnapshot: (snapshotDate?: string) => {
      const q = snapshotDate ? `/analytics/net-worth/snapshot?snapshot_date=${encodeURIComponent(snapshotDate)}` : '/analytics/net-worth/snapshot';
      return this.post<NetWorthSnapshotPoint>(q);
    },
    getAnomalies: (period = 'this_month', startDate?: string, endDate?: string) => {
      let q = `/analytics/anomalies?period=${period}`;
      if (startDate) q += `&start_date=${startDate}`;
      if (endDate) q += `&end_date=${endDate}`;
      return this.get<AnomalyResponse>(q);
    },
    getFinancialHealth: () => this.get<FinancialHealthResponse>('/analytics/financial-health'),
    getInsights: (period = 'this_month', startDate?: string, endDate?: string) => {
      let q = `/analytics/insights?period=${period}`;
      if (startDate) q += `&start_date=${startDate}`;
      if (endDate) q += `&end_date=${endDate}`;
      return this.get<InsightsResponse>(q);
    },
  };

  alerts = {
    list: (unreadOnly = false, limit = 50) => this.get<AlertResponse[]>(`/alerts?unread_only=${unreadOnly}&limit=${limit}`),
    summary: () => this.get<AlertSummary>('/alerts/summary'),
    markRead: (id: string) => this.patch<AlertResponse>(`/alerts/${id}/read`),
    evaluate: () => this.post<AlertResponse[]>('/alerts/evaluate'),
  };

  ai = {
    health: () =>
      this.get<AIHealthResponse>('/ai/health'),
    chat: (data: ChatRequest) =>
      this.post<ChatResponse>('/ai/chat', data),
    listConversations: () =>
      this.get<ConversationResponse[]>('/ai/conversations'),
    createConversation: (title?: string) =>
      this.request<ConversationResponse>(`/ai/conversations?title=${encodeURIComponent(title || 'New Financial Chat')}`, { method: 'POST' }),
    getConversation: (id: string) =>
      this.get<ConversationResponse>(`/ai/conversations/${id}`),
    listMessages: (id: string) =>
      this.get<MessageItemResponse[]>(`/ai/conversations/${id}/messages`),
    deleteConversation: (id: string) =>
      this.delete<void>(`/ai/conversations/${id}`),
  };

  calculators = {
    calculateTax: (data: TaxCalculatorRequest) =>
      this.post<TaxCalculatorResponse>('/calculators/tax', data),
    calculateFIRE: (data: FIRECalculatorRequest) =>
      this.post<FIRECalculatorResponse>('/calculators/fire', data),
    calculateLoanPrepayment: (data: LoanPrepaymentRequest) =>
      this.post<LoanPrepaymentResponse>('/calculators/loan-prepayment', data),
  };
}

export const api = new ApiClient();
