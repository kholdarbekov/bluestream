/**
 * A link that opens one record names it in the query string (`/users?user_id=41`). Only a positive whole number is an
 * id; anything else (abc, empty, 0, -3, 1.5) is null, and the page opens as if the link had none.
 */
export const linkedId = (searchParams, name) => {
  const value = searchParams.get(name);
  return value && /^[1-9]\d*$/.test(value) ? Number(value) : null;
};

/** The same query without `name`: what a page writes back when its record is closed. */
export const withoutParam = (searchParams, name) => {
  const rest = new URLSearchParams(searchParams);
  rest.delete(name);
  return rest;
};
