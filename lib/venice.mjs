import OpenAI from "openai";

export const VENICE_BASE_URL = "https://api.venice.ai/api/v1";

// GLM 5.2 (zai-org-glm-5-2) é privado, mas ainda tem filtro de conteúdo.
// glm-5-3-flash-uncensored é privado, sem filtro, com código, visão e raciocínio.
export const DEFAULT_VENICE_MODEL = "glm-5-3-flash-uncensored";

export function createVeniceClient() {
  const apiKey = process.env.VENICE_API_KEY;
  if (!apiKey) {
    throw new Error("VENICE_API_KEY ausente. Defina a chave no arquivo .env.");
  }

  return new OpenAI({
    apiKey,
    baseURL: VENICE_BASE_URL,
  });
}

export function veniceModel() {
  return process.env.VENICE_MODEL || DEFAULT_VENICE_MODEL;
}
