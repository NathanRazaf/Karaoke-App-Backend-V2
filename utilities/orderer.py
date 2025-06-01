import heapq
from collections import defaultdict


def assert_correct_order(items, check_duplicate_titles=True):
    """Assert that items are in the correct order based on criteria"""

    # Rule 1: Fairness constraint - A user should not sing if there are upcoming songs
    # from users who have sung strictly less than them

    # First, let's simulate the session progression
    user_sing_counts = {}

    # Initialize all users with 0 counts
    for item in items:
        username = item['username']
        if username not in user_sing_counts:
            user_sing_counts[username] = 0

    # Now simulate the session song by song
    for current_index, current_item in enumerate(items):
        current_user = current_item['username']

        # Before this user sings, check if it's fair
        current_user_count = user_sing_counts[current_user]

        # Look at remaining songs (after current position) to see who still wants to sing
        remaining_songs = items[current_index + 1:]
        remaining_users = set(item['username'] for item in remaining_songs)

        # Check fairness: current user should not sing if there are users in the remaining
        # songs who have sung strictly less than the current user
        for remaining_user in remaining_users:
            remaining_user_count = user_sing_counts[remaining_user]
            if remaining_user_count < current_user_count:
                return False

        # Now this user sings (increment their count)
        user_sing_counts[current_user] += 1

    if not check_duplicate_titles:
        return True

    # Rule 2: No songs with the same title should be going twice in a row
    last_title = None
    for item in items:
        if last_title is not None and last_title == item['title']:
            return False
        last_title = item['title']

    return True


def reorder_items(items):
    """
    Two-pass approach:
    1. Priority queue for fair ordering
    2. Simple duplicate fixing by moving duplicate items away from each other
    """
    if not items:
        return items

    # Separate completed and pending items
    completed_items = [item for item in items if item.get('is_completed', False)]
    pending_items = [item for item in items if not item.get('is_completed', False)]

    if not pending_items:
        return completed_items

    # Count completed songs per user
    user_sing_counts = defaultdict(int)
    for item in completed_items:
        username = item['username']
        user_sing_counts[username] += 1

    # Group pending items by user
    user_pending_queues = defaultdict(list)
    for item in pending_items:
        username = item['username']
        user_pending_queues[username].append(item)

    # Create priority queue: (sing_count, user_id, username)
    priority_queue = []
    user_id = 0

    for username in user_pending_queues:
        heapq.heappush(priority_queue, (user_sing_counts[username], user_id, username))
        user_id += 1

    # First pass: Create fair ordering using priority queue
    ordered_pending_items = []

    while priority_queue:
        # Get user with lowest sing count
        current_count, uid, username = heapq.heappop(priority_queue)

        # Take one song from this user
        if user_pending_queues[username]:
            song = user_pending_queues[username].pop(0)
            ordered_pending_items.append(song)

            # If this user has more songs, put them back in queue with updated count
            if user_pending_queues[username]:
                heapq.heappush(priority_queue, (current_count + 1, uid, username))

    # Combine completed and pending items
    result = completed_items + ordered_pending_items

    # Second pass: Fix duplicates by moving duplicate items away from each other
    result = fix_duplicates(result)

    return result


def fix_duplicates(items):
    """
    Go through list pair by pair, try to move duplicates away.
    """
    result = items.copy()

    # Find first non-completed position
    first_non_completed = 0
    for i, item in enumerate(result):
        if not item.get('is_completed', False):
            first_non_completed = i
            break

    # Go through the list looking for consecutive duplicates
    i = first_non_completed
    while i < len(result) - 1:
        if result[i]['title'] == result[i + 1]['title']:
            # Found duplicate at positions i and i+1
            # Try to move the first duplicate (i) backwards
            if try_move_item_backwards(result, i, first_non_completed):
                # Successfully moved item i backwards, check the same position again
                # since a new item moved into position i
                continue
            # If couldn't move i backwards, try to move second duplicate (i+1) forwards
            elif try_move_item_forwards(result, i + 1):
                # Successfully moved item i+1 forwards, check the same position again
                continue
            else:
                # Couldn't fix this duplicate, move to next position
                i += 1
        else:
            # No duplicate, move to next position
            i += 1

    return result


def try_move_item_backwards(items, item_pos, first_non_completed):
    """
    Try to move item at item_pos to an earlier position to break up duplicates.
    """
    item_to_move = items[item_pos]

    # Try each position from first_non_completed to just before item_pos
    for target_pos in range(first_non_completed, item_pos):
        # Create test arrangement
        test_items = items.copy()

        # Remove item from current position and insert at target position
        removed_item = test_items.pop(item_pos)
        test_items.insert(target_pos, removed_item)

        # Check if this maintains fairness and reduces duplicates
        if assert_correct_order(test_items, check_duplicate_titles=False):
            # Check if this actually fixes the duplicate problem
            if (item_pos == 0 or test_items[item_pos]['title'] != test_items[item_pos - 1]['title']) and \
                    (item_pos >= len(test_items) - 1 or test_items[item_pos]['title'] != test_items[item_pos + 1][
                        'title']):
                # Success! Update the original list
                items[:] = test_items
                return True

    return False


def try_move_item_forwards(items, item_pos):
    """
    Try to move item at item_pos to a later position to break up duplicates.
    """
    item_to_move = items[item_pos]

    # Try each position from just after item_pos to the end
    for target_pos in range(item_pos + 1, len(items)):
        # Create test arrangement
        test_items = items.copy()

        # Remove item from current position and insert at target position
        removed_item = test_items.pop(item_pos)
        test_items.insert(target_pos, removed_item)

        # Check if this maintains fairness and reduces duplicates
        if assert_correct_order(test_items, check_duplicate_titles=False):
            # Check if this actually fixes the duplicate problem at the original position
            if item_pos >= len(test_items) or item_pos == 0 or \
                    test_items[item_pos - 1]['title'] != test_items[item_pos]['title']:
                # Success! Update the original list
                items[:] = test_items
                return True

    return False