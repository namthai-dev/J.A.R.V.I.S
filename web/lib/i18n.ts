export type Translate = (key: string, params?: Record<string, string | number>) => string;

export function makeTranslate(
  translations: Record<string, Record<string, string>>,
  defaultLanguage: string,
  language: string,
): Translate {
  return (key, params) => {
    const template =
      translations[language]?.[key] ??
      translations[defaultLanguage]?.[key] ??
      key;
    if (!params) return template;
    return template.replace(/\{(\w+)\}/g, (match, name: string) =>
      Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : match,
    );
  };
}
