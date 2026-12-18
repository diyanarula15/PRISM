/**
 * What Clara still needs, read from the live form, so a detail typed by hand or tapped as a quick reply is
 * never asked for again. Same order and wording as `_build_concierge` in backend/app/nlp/parser.py, which
 * words every reply to a message; this covers the moments between messages.
 */
const QUESTIONS = [
  ['country', 'Where are you dreaming of flying off to?', '"to Japan"'],
  ['departure', "Please, could you tell me which city you're planning to leave from?", '"from Bengaluru"'],
  ['nights', 'How many nights were you hoping to stay?', '"5"'],
  ['adults', 'Who will be joining you: how many adults, and any children?', '"2 adults"'],
  ['child_ages', "And how old are the children? I need each child's age.", '"6 and 9"'],
  ['budget', 'And what total budget in rupees would you like me to stay comfortably within?', '"3 lakh"'],
  ['start_date', 'When would you like to arrive, or are you flexible with your dates?', '"10 April" or "flexible"'],
];

/** @returns {{ field: string, text: string } | null} the next question, or null when nothing is missing */
export function nextQuestion(form, { pendingChildren = null } = {}) {
  const hit = QUESTIONS.find(([field]) => form[field] === '' && (field !== 'child_ages' || pendingChildren));
  return hit ? { field: hit[0], text: hit[1] } : null;
}

/** An example answer to the question on screen, for the input's placeholder. */
export function exampleAnswer(field) {
  return QUESTIONS.find(([name]) => name === field)?.[2] ?? null;
}
