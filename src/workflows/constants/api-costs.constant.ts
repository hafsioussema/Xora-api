/**
 * API Costs Mapping for Cost Optimization Analysis
 * Used by the Workflow Optimizer to detect cost-saving opportunities
 */

export interface ApiCostConfig {
  name: string;
  costs?: Record<string, any>;
  avgRequestCost?: number;
  tier?: string;
}

export const API_COSTS: Record<string, ApiCostConfig> = {
  openai: {
    name: 'OpenAI',
    costs: {
      'gpt-4-turbo': { input: 0.01, output: 0.03, per: 1000 },
      'gpt-4': { input: 0.03, output: 0.06, per: 1000 },
      'gpt-3.5-turbo': { input: 0.0005, output: 0.0015, per: 1000 },
      'gpt-4o': { input: 0.005, output: 0.015, per: 1000 },
    },
    avgRequestCost: 0.02, // per request estimate
  },
  groq: {
    name: 'Groq',
    costs: {
      'mixtral-8x7b': { input: 0.00024, output: 0.00024, per: 1000 },
      'llama-2-70b': { input: 0.0007, output: 0.0007, per: 1000 },
      'whisper-large-v3-turbo': { input: 0.00005, output: 0, per: 1000 }, // speech-to-text
    },
    avgRequestCost: 0.0005,
  },
  anthropic: {
    name: 'Anthropic',
    costs: {
      'claude-3-opus': { input: 0.015, output: 0.075, per: 1000 },
      'claude-3-sonnet': { input: 0.003, output: 0.015, per: 1000 },
      'claude-3-haiku': { input: 0.00025, output: 0.00125, per: 1000 },
    },
    avgRequestCost: 0.01,
  },
  airtable: {
    name: 'Airtable',
    costs: {
      free: 0,
      pro: 20,
      team: 45,
      enterprise: 'custom',
    },
    avgRequestCost: 0, // included in subscription
  },
  stripe: {
    name: 'Stripe',
    costs: {
      'per-transaction': 0.029, // 2.9% + $0.30
    },
    avgRequestCost: 0.029,
  },
  sendgrid: {
    name: 'SendGrid',
    costs: {
      free: 0,
      pro: 19.95,
      advanced: 99.95,
    },
    avgRequestCost: 0,
  },
  twilio: {
    name: 'Twilio',
    costs: {
      'sms-outbound': 0.0075,
      'sms-inbound': 0.0075,
      'voice-inbound': 0.0085,
      'voice-outbound': 0.0085,
    },
    avgRequestCost: 0.008,
  },
  'google-sheets': {
    name: 'Google Sheets',
    costs: {
      'requests-per-day': 500000, // free tier
    },
    avgRequestCost: 0,
  },
  slack: {
    name: 'Slack',
    costs: {
      free: 0,
      pro: 12.5,
      business: 25,
    },
    avgRequestCost: 0,
  },
  github: {
    name: 'GitHub',
    costs: {
      free: 0,
      pro: 4,
      team: 21,
    },
    avgRequestCost: 0,
  },
  hubspot: {
    name: 'HubSpot',
    costs: {
      free: 0,
      starter: 50,
      professional: 800,
    },
    avgRequestCost: 0,
  },
  mailchimp: {
    name: 'Mailchimp',
    costs: {
      free: 0,
      standard: 20,
      premium: 350,
    },
    avgRequestCost: 0,
  },
  zapier: {
    name: 'Zapier',
    costs: {
      free: 0,
      starter: 24.5,
      professional: 49,
    },
    avgRequestCost: 0,
  },
};

/**
 * Get estimated monthly cost savings by switching providers
 * e.g., OpenAI GPT-4 to Groq Mixtral (40x cheaper)
 */
export const COST_COMPARISONS = {
  'openai.gpt-4-to-groq': {
    from: 'openai',
    to: 'groq',
    savings: 0.98, // 98% cheaper
    estimatedMonthlySavings: '~$50-500 depending on usage',
  },
  'openai.gpt-3.5-to-groq': {
    from: 'openai',
    to: 'groq',
    savings: 0.999, // 99.9% cheaper
    estimatedMonthlySavings: '~$100-1000 depending on usage',
  },
  'anthropic-to-groq': {
    from: 'anthropic',
    to: 'groq',
    savings: 0.95, // 95% cheaper
    estimatedMonthlySavings: '~$20-200 depending on usage',
  },
};

/**
 * Performance impact of common operations
 */
export const PERFORMANCE_METRICS = {
  'sequential-api-calls': {
    improvement: '2x-10x faster',
    method: 'Use HTTP batch node or conditional logic',
  },
  'missing-error-handlers': {
    improvement: '23% reduction in failed runs',
    method: 'Add error-catch nodes',
  },
  'data-caching': {
    improvement: '60% fewer API calls',
    method: 'Cache Google Sheets/database results',
  },
  'redundant-nodes': {
    improvement: '10-30% workflow overhead reduction',
    method: 'Merge duplicate operations',
  },
};
