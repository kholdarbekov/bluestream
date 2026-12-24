import { useMemo } from 'react';
import { useInfiniteQuery } from '@tanstack/react-query';

/**
 * The open conversation of a Support Inbox tab, polled every `pollMs`. Page 1 is the newest messages;
 * `loadEarlier` adds the pages before them. `thread` is page 1's payload, `messages` runs oldest first. While not
 * `enabled` nothing is read; turning it on again reads afresh.
 */
const useThreadPages = ({ queryKey, activeId, fetchPage, pollMs, enabled }) => {
  const { data, hasNextPage, fetchNextPage, isFetchingNextPage } = useInfiniteQuery({
    queryKey: [queryKey, activeId],
    queryFn: ({ pageParam }) => fetchPage(activeId, pageParam),
    initialPageParam: 1,
    getNextPageParam: ({ data: page }) => (page.page * page.per_page < page.total ? page.page + 1 : undefined),
    enabled: enabled && Boolean(activeId),
    refetchInterval: activeId ? pollMs : false,
  });
  const messages = useMemo(() => {
    const oldestFirst = [...(data?.pages || [])].reverse().flatMap((threadPage) => threadPage.data.items);
    // A message that arrives between two page reads pushes one onto both pages: keep it once.
    return [...new Map(oldestFirst.map((m) => [m.id, m])).values()];
  }, [data]);

  return {
    thread: data?.pages?.[0]?.data,
    messages,
    hasEarlier: hasNextPage,
    loadEarlier: fetchNextPage,
    loadingEarlier: isFetchingNextPage,
  };
};

export default useThreadPages;
