// A van as the Van stock page names it in a title or a row: its name and plate ("Damas 01A123BC"), or the name alone.
export const vanLabel = (van) => [van?.name, van?.plate_number].filter(Boolean).join(' ');

export default vanLabel;
