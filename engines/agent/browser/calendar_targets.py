"""Owned targets of the open Netcore campaign calendar, shared by the channel adapters.

The calendar widget (month/year header, day grid, hour and minute selects, Apply) is the same
across SMS and RCS and is read by the shared ``SCHEDULE_VIEW``. Given that view and the approved
time, this offers each calendar part with its current state and names the next unmet condition.
It observes; the channel Observer still verifies the applied schedule independently.
"""

import calendar
import json
import re
from datetime import datetime


def schedule_calendar_view(when):
    from modules.whatsapp.schedule_draft import SCHEDULE_VIEW

    settings = {'day': when.day, 'hour': when.hour, 'minute': when.minute,
                'months': list(calendar.month_abbr)[1:] + list(calendar.month_name)[1:]}
    view = SCHEDULE_VIEW.replace(
        r'[a-z]{3,9} \d{1,2}, \d{4}|\d{4}-\d\d-\d\d',
        r'[a-z]{3,9} \d{1,2}, \d{4}|\d{1,2} [a-z]{3,9} \d{4}|\d{4}-\d\d-\d\d',
    ).replace(
        "   const pair=timedropdowns(popup);",
        """   if(days.length>1){
     // Adjacent-month cells repeat day numbers (live 46495247: a December grid). The shown month starts at
     // its first cell reading 1; the approved day is the first matching cell after it.
     const cells=selectLeaf(byText(popup,'td,[role=gridcell],button,[role=button]',/^\\d{1,2}$/));
     const first=cells.findIndex(e=>norm(caption(e))==='1');
     const inMonth=first<0?[]:cells.slice(first).filter(e=>days.includes(e));
     if(inMonth.length)days.splice(0,days.length,inMonth[0]);
   }
   const pair=timedropdowns(popup);""",
    ).replace('widget={month,year,', 'widget={root:describe(popup),month,year,')
    assert view.count('const inMonth') == 1 and 'root:describe(popup)' in view and '\\d{1,2} [a-z]{3,9}' in view
    return view.replace('SETTINGS', json.dumps(settings))


def schedule_display(text):
    """The displayed schedule as a wall time: the shared WhatsApp/RCS formats, their variants with a comma after
    the year, seconds or a trailing zone, and day-first numeric dates. None when it cannot be read."""
    from modules.whatsapp.schedule_draft import _parse_display

    value = re.sub(r'\s+', ' ', str(text or '')).strip()
    value = re.sub(r'\s*(\([^)]*\)|\b(?:IST|GMT[+-]?\d{0,2}:?\d{0,2}|[A-Za-z]+/[A-Za-z_]+))\s*$', '', value)
    value = re.sub(r'(\d{4}),', r'\1', value)
    value = re.sub(r'\b(\d{1,2}:\d\d):\d\d\b', r'\1', value)
    value = re.sub(r'\s+(?:at|,)\s+', ' ', value).strip()
    parsed = _parse_display(value)
    for pattern in ('%d/%m/%Y %H:%M', '%d/%m/%Y %I:%M %p', '%d-%m-%Y %H:%M', '%d-%m-%Y %I:%M %p',
                    '%d-%b-%Y %H:%M', '%d-%b-%Y %I:%M %p', '%b %d %Y %H:%M', '%b %d %Y %I:%M %p'):
        if parsed is not None:
            break
        try:
            parsed = datetime.strptime(value, pattern)
        except ValueError:
            continue
    return parsed


def calendar_targets(calendar_view, when, add, pending, record=None):
    """Offer the open calendar's parts through ``add``; append unmet conditions to ``pending``.

    Returns True when the approved day, hour and minute are all shown and Apply is offered.
    ``record`` receives the observed picker state for the channel's trace.
    """
    hour, minute = (str(calendar_view.get(key) or '') for key in ('hour_value', 'minute_value'))
    hour_ok = hour.isdecimal() and int(hour) == when.hour
    minute_ok = minute.isdecimal() and int(minute) == when.minute
    month_ok = (calendar_view.get('year') == when.year and calendar_view.get('month') in
                {when.strftime('%B').lower(), when.strftime('%b').lower()})
    day_ok = month_ok and bool(calendar_view.get('day_selected'))
    if record is not None:
        record(month=calendar_view.get('month'), year=calendar_view.get('year'),
               day_count=calendar_view.get('day_count'), day_selected=calendar_view.get('day_selected'),
               hour_value=hour or None, minute_value=minute or None,
               hour_tag=(calendar_view.get('hour') or {}).get('tag'),
               minute_tag=(calendar_view.get('minute') or {}).get('tag'),
               apply_bound=bool(calendar_view.get('apply')), next_bound=bool(calendar_view.get('next')),
               previous_bound=bool(calendar_view.get('previous')))
    if not month_ok:
        add(calendar_view.get('next'), purpose='calendar next month')
        add(calendar_view.get('previous'), purpose='calendar previous month')
        pending.append(f'CALENDAR_SHOWS_{str(calendar_view.get("month")).upper()}_'
                       f'{calendar_view.get("year")}_NAVIGATE_TO_{when.strftime("%b").upper()}_{when.year}')
    else:
        add(calendar_view.get('day'), purpose=f'approved day {when.day} of the shown month: '
            + ('selected' if day_ok else 'click it to select'))
        if not day_ok:
            pending.append(f'CLICK_APPROVED_DAY_{when.day}' if calendar_view.get('day')
                           else f'APPROVED_DAY_{when.day}_NOT_UNIQUE_IN_CALENDAR')
    add(calendar_view.get('hour'), values=[str(when.hour), when.strftime('%H')],
        purpose=f'calendar hour select: shows {hour or "unknown"}; '
                f'browser_select {when.strftime("%H")}' + (' (already set)' if hour_ok else ''))
    add(calendar_view.get('minute'), values=[str(when.minute), when.strftime('%M')],
        purpose=f'calendar minute select: shows {minute or "unknown"}; '
                f'browser_select {when.strftime("%M")}' + (' (already set)' if minute_ok else ''))
    for name, purpose in (('hour_option', 'approved hour option'), ('minute_option', 'approved minute option')):
        add(calendar_view.get(name), purpose=purpose)
    if not hour_ok:
        pending.append(f'HOUR_SHOWS_{hour or "UNKNOWN"}_SELECT_{when.strftime("%H")}')
    if not minute_ok:
        pending.append(f'MINUTE_SHOWS_{minute or "UNKNOWN"}_SELECT_{when.strftime("%M")}')
    if day_ok and hour_ok and minute_ok:
        add(calendar_view.get('apply'), 'commit', purpose='Apply of this calendar: the approved date and '
                                                         'time are set; click it once')
        return True
    return False
