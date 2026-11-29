import { createVeniceClient, veniceModel } from "../lib/venice.mjs";

const model = veniceModel();
const client = createVeniceClient();

const completion = await client.chat.completions.create({
  model,
  messages: [
    {
      role: "user",
      content: "Responda em uma frase curta: a API da Venice respondeu?",
    },
  ],
  max_tokens: 256,
});

const message = completion.choices[0]?.message;
const text = message?.content?.trim();

console.log(`modelo: ${completion.model || model}`);
console.log(text || JSON.stringify(message));
