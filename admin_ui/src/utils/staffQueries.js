// Every list that shows a staff member, offers one in a picker, or counts their work. A person who leaves staff or comes
// back changes all of them.
const STAFF_QUERY_KEYS = [
  ['users'],
  ['staffOverview'],
  ['staffDeliveryPersons'],
  ['staffDeliveryPerson'],
  ['staffOperators'],
  ['staffInviteDeliveryPersons'],
  ['staffInviteOperators'],
  ['staffInviteSalesAgents'],
  ['salesAgents'],
  ['salesAgentOptions'],
  ['staffFormer'],
  ['staffDeparture'],
  ['outlets'],
  ['outlet'],
  ['dispatchSnapshot'],
  ['salesPay'],
  ['vanStock', 'drivers'],
];

export const invalidateStaffQueries = (queryClient) => {
  STAFF_QUERY_KEYS.forEach((queryKey) => queryClient.invalidateQueries({ queryKey }));
};
