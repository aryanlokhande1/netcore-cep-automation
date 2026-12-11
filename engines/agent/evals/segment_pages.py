"""Pages modelled on the captured Netcore pages, holding invented contacts that no reading may return."""
PRIVATE = ('invented.person@example.test', '919000000001', 'Inventa Persona', 'Another list')
CONFIG = {'list_name': 'ATTO_TEST_LIST', 'list_id': None, 'file_name': 'atto-1-u1.csv', 'request_id': None,
          'log_query': 'atto-1-u1.csv', 'columns': ['CUSTID', 'EMAIL', 'MOBILE', 'FIRSTNAME'], 'description': '',
          'mapping': {'CUSTID': 'CUSTID', 'EMAIL': 'EMAIL', 'MOBILE': 'MOBILE', 'FIRSTNAME': 'FIRST_NAME'}, 'defaults': {}}


def lists(rows, total, search=None):
    body = ''.join(
        f'<tr><td>x</td><td><div class="nxt-list-split-title"><span id="name">{name}</span></div></td><td>1 Jan</td>'
        f'<td>{users}</td><td><button id="more_vert_{ident}">more_vert</button></td></tr>' for ident, name, users in rows)
    box = ('<button data-sit="contact-lists-search-open">search</button>' if search is None else
           f'<input data-sit="contact-lists-search" value="{search}">')
    return (f'<nxt-lists-listing><div class="nxt-listing-title">Lists ({total})</div>{box}<button>Create New</button>'
            f'<nxt-data-table><table><tbody>{body}</tbody></table></nxt-data-table></nxt-lists-listing>')


MAPPING = ''.join(
    f'<tr><td>{column}</td><td>{PRIVATE[0]}</td><td><ngn-attribute-dropdown formcontrolname="mapped_attribute">'
    f'<input value="{attribute}"></ngn-attribute-dropdown></td><td><input formcontrolname="default_value"></td></tr>'
    for column, attribute in CONFIG['mapping'].items())
NEXT = '<button data-sit="contact-next-step">NEXT STEP</button>'
LOGS = (f'<nxt-view-logs><input data-sit="contact-view-logs-search" value="atto-1-u1.csv"><nxt-data-table>'
        f'<table class="nxt-table"><tbody><tr><td><span class="mb-0">700001</span></td><td class="nxt-vl-file-name"><a>'
        f'<span>atto-1-u1.csv</span></a></td><td class="nxt-vl-selected-lists"><a>1</a></td><td>{PRIVATE[0]}</td>'
        f'<td><div class="nxt-square-pill">Completed</div></td></tr></tbody></table></nxt-data-table></nxt-view-logs>')
PAGES = {
    'found': lists([('40001', 'ATTO_TEST_LIST', '0'), ('40002', PRIVATE[3], '8')], 2, 'ATTO_TEST_LIST'),
    'lists': lists([('40002', PRIVATE[3], '8')], 40),
    'create': '<nxt-create-list><input data-sit="lname" value="ATTO_TEST_LIST"><input data-sit="description">'
              '<button id="save_filter">SAVE</button></nxt-create-list>',
    'drawer': '<nxt-add-contacts><mat-radio-button data-sit="add-contacts-radio-identified"><input type="radio" name="a" checked>'
              '<label>Identified</label></mat-radio-button><mat-radio-button data-sit="add-contacts-radio-upload-bulk">'
              '<input type="radio" name="b"><label>Bulk upload</label></mat-radio-button>'
              '<button data-sit="add-contacts-proceed">NEXT</button></nxt-add-contacts>',
    'upload': '<nxt-upload-file><nxt-file-upload><input type="file"></nxt-file-upload>'
              '<span class="nxt-semi-bold word-break">atto-1-u1.csv</span><h3>Fix typos</h3>'
              '<button role="switch" aria-checked="true">on</button><mat-select id="nxt-select_lists_dropdown">'
              '<mat-chip-option><button role="option">ATTO_TEST_LIST</button></mat-chip-option></mat-select></nxt-upload-file>' + NEXT,
    'mapping': '<a data-sit="contact-header-tab-map-attributes" class="active">Map</a><nxt-map-attributes><table><tbody>'
               + MAPPING + f'</tbody></table></nxt-map-attributes><p>{PRIVATE[1]} {PRIVATE[2]}</p>' + NEXT,
    'status': '<a data-sit="contact-header-tab-status" class="active">Status</a><nxt-status><h3>Upload request successful</h3>'
              '<div class="nxt-card"><p class="nxt-small">Upload request id: 700001</p></div></nxt-status>'
              '<button data-sit="contact-done">DONE</button>',
    'logs': LOGS,
}


def problems(name, facts):
    """What is wrong with a reading of one page (empty: nothing)."""
    def lists_ok():
        found = facts['lists']
        return found['exact'] == 1 and found['total'] == 2 and found['search'] == 'name' and (
            found['found'] == [{'id': '40001', 'name': 'exact', 'users': 0}])
    expected = {
        'found': lists_ok,
        'lists': lambda: facts['lists']['search'] is None and facts['lists']['total'] == 40 and not facts['lists']['found']
            and {'search_open', 'create_new'} <= set(facts['controls']),
        'create': lambda: facts['create'] == {'name': True, 'description': True, 'submit': True},
        'drawer': lambda: facts['drawer'] == {'identified': True, 'bulk': False, 'next': True},
        'upload': lambda: facts['upload'] == {'inputs': 1, 'file': True, 'any_file': True, 'next': True,
                                              'fix_typos': 'true', 'chips': 1, 'list': True}
            and 'file_input' in facts['controls'],
        'mapping': lambda: facts['mapping'] == {'rows': 4, 'complete': True, 'problems': [], 'next': True},
        'status': lambda: facts['status'] == {'accepted': True, 'request_id': '700001'} and 'done' in facts['controls'],
        'logs': lambda: facts['logs']['found'] == [{'request_id': '700001', 'file': True, 'request': False,
                                                    'status': 'Completed', 'lists': 1}] and facts['logs']['search'] == 'set',
    }[name]
    import json

    shown = json.dumps(facts)
    return ([] if expected() else ['misread']) + ['private value returned' for value in PRIVATE if value in shown]
