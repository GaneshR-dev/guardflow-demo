// True when both values are filled in and the same. Use it to enable Save.
export const passwordsMatch = (password: string, confirm: string) => password !== '' && password === confirm;
