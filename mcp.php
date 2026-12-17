<?php
/*
 * Karmma & Kocktails: a small read-only MCP server (Model Context Protocol, Streamable HTTP, no sessions).
 * It answers from agent-data.json, which tools/build.py writes from the same data as the pages.
 * No database, nothing is written or stored, and no input is used as a file name or a command.
 * Source: src/server/mcp.php. Published as /mcp.php and reached at /mcp (see .htaccess).
 */
ini_set('display_errors', '0');

const KK_SERVER_NAME = 'karmma-and-kocktails';
const KK_SERVER_VERSION = '1.0.0';
const KK_PROTOCOLS = ['2025-11-25', '2025-06-18', '2025-03-26'];
const KK_MAX_BODY = 16384;
const KK_MAX_MATCHES = 40;

header('Access-Control-Allow-Origin: *');
header('Access-Control-Allow-Methods: POST, OPTIONS');
header('Access-Control-Allow-Headers: Content-Type, Accept, MCP-Protocol-Version, Mcp-Session-Id');
header('X-Content-Type-Options: nosniff');
header('Cache-Control: no-store');

function kk_send($status, $body = null)
{
    http_response_code($status);
    if ($body !== null) {
        header('Content-Type: application/json; charset=utf-8');
        echo json_encode($body, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
    }
    exit;
}

function kk_error($id, $code, $message, $status = 200)
{
    kk_send($status, ['jsonrpc' => '2.0', 'id' => $id, 'error' => ['code' => $code, 'message' => $message]]);
}

function kk_result($id, $result)
{
    kk_send(200, ['jsonrpc' => '2.0', 'id' => $id, 'result' => $result]);
}

function kk_data($id)
{
    $text = @file_get_contents(__DIR__ . '/agent-data.json');
    $data = $text === false ? null : json_decode($text, true);
    if (!is_array($data) || empty($data['restaurants'])) {
        kk_error($id, -32603, 'The restaurant data is not available.');
    }
    return $data;
}

function kk_tools()
{
    $restaurant = ['type' => 'string', 'enum' => ['grapevine', 'dallas'], 'description' => 'Which restaurant.'];
    $readOnly = ['readOnlyHint' => true, 'openWorldHint' => false];
    return [
        [
            'name' => 'get_restaurant_info',
            'title' => 'Restaurant information',
            'description' => 'Address, phone, opening hours, happy hour, common questions and the links to order, '
                . 'reserve and get directions, for the Grapevine or Dallas restaurant (both when none is given).',
            'inputSchema' => ['type' => 'object', 'properties' => ['restaurant' => $restaurant],
                'additionalProperties' => false],
            'annotations' => $readOnly,
        ],
        [
            'name' => 'search_menu',
            'title' => 'Search the menu',
            'description' => 'Dishes and drinks with prices from one restaurant menu. Give words such as "momo" or '
                . '"chicken biryani". Without words it lists the menu sections.',
            'inputSchema' => ['type' => 'object', 'properties' => ['restaurant' => $restaurant,
                'query' => ['type' => 'string', 'maxLength' => 100, 'description' => 'Words to look for.']],
                'required' => ['restaurant'], 'additionalProperties' => false],
            'annotations' => $readOnly,
        ],
    ];
}

function kk_plain($text)
{
    return strtolower(str_replace(['é', 'É', 'è'], 'e', $text));
}

/* Every word of the query must be in the section name, dish name, description or price options. */
function kk_search($menu, $query)
{
    $words = array_slice(preg_split('/\s+/', trim(kk_plain($query)), -1, PREG_SPLIT_NO_EMPTY), 0, 8);
    $found = [];
    foreach ($menu as $section) {
        foreach ($section['items'] as $item) {
            $hay = kk_plain($section['category'] . ' ' . $item['name'] . ' ' . ($item['description'] ?? '') . ' '
                . $item['price'] . (empty($item['vegetarian']) ? '' : ' vegetarian'));
            foreach ($words as $word) {
                if (strpos($hay, $word) === false) {
                    continue 2;
                }
            }
            $found[] = ['section' => $section['category']] + $item;
        }
    }
    return $found;
}

function kk_text($value, $isError = false)
{
    $text = is_string($value) ? $value
        : json_encode($value, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
    return ['content' => [['type' => 'text', 'text' => $text]], 'isError' => $isError];
}

function kk_call($id, $name, $args)
{
    if ($name !== 'get_restaurant_info' && $name !== 'search_menu') {
        kk_error($id, -32602, 'Unknown tool.');
    }
    $data = kk_data($id);
    $key = $args['restaurant'] ?? null;
    if ($key !== null && (!is_string($key) || !isset($data['restaurants'][$key]))) {
        return kk_text('Unknown restaurant. Use "grapevine" or "dallas".', true);
    }
    if ($name === 'get_restaurant_info') {
        $rows = [];
        foreach ($data['restaurants'] as $k => $row) {
            if ($key === null || $k === $key) {
                unset($row['menu']);
                $rows[$k] = $row;
            }
        }
        return kk_text(['name' => $data['name'], 'website' => $data['website'], 'cuisine' => $data['cuisine'],
            'updated' => $data['updated'], 'restaurants' => $rows]);
    }
    if ($key === null) {
        return kk_text('Say which restaurant: "grapevine" or "dallas".', true);
    }
    $menu = $data['restaurants'][$key]['menu'];
    $link = $data['restaurants'][$key]['links']['menu'];
    $query = $args['query'] ?? '';
    if (!is_string($query) || strlen($query) > 100) {
        return kk_text('"query" must be a short text.', true);
    }
    if (trim($query) === '') {
        $sections = [];
        foreach ($menu as $section) {
            $sections[] = ['section' => $section['category'], 'items' => count($section['items'])];
        }
        return kk_text(['restaurant' => $key, 'sections' => $sections, 'full_menu' => $link]);
    }
    $found = kk_search($menu, $query);
    return kk_text(['restaurant' => $key, 'matches' => count($found),
        'items' => array_slice($found, 0, KK_MAX_MATCHES), 'full_menu' => $link]);
}

$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
if ($method === 'OPTIONS') {
    kk_send(204);
}
if ($method !== 'POST') {
    header('Allow: POST, OPTIONS');
    kk_error(null, -32600, 'This is an MCP endpoint: send JSON-RPC 2.0 messages with POST.', 405);
}
$raw = file_get_contents('php://input', false, null, 0, KK_MAX_BODY + 1);
if ($raw === false || strlen($raw) > KK_MAX_BODY) {
    kk_error(null, -32600, 'Request too large.', 413);
}
$msg = json_decode($raw, false, 16);
if (json_last_error() !== JSON_ERROR_NONE) {
    kk_error(null, -32700, 'Parse error.', 400);
}
if (!is_object($msg) || ($msg->jsonrpc ?? null) !== '2.0') {
    kk_error(null, -32600, 'Send one JSON-RPC 2.0 message at a time.', 400);
}
$hasId = property_exists($msg, 'id');
$id = $hasId && (is_string($msg->id) || is_int($msg->id)) ? $msg->id : null;
if (!isset($msg->method) || !is_string($msg->method)) {
    if (property_exists($msg, 'result') || property_exists($msg, 'error')) {
        kk_send(202);   // an answer from the client: nothing to do
    }
    kk_error($id, -32600, 'Invalid request.', 400);
}
if (!$hasId) {
    kk_send(202);       // a notification
}
if ($id === null) {
    kk_error(null, -32600, 'The id must be a text or a whole number.', 400);
}
$params = isset($msg->params) && is_object($msg->params) ? (array) $msg->params : [];
$sent = $_SERVER['HTTP_MCP_PROTOCOL_VERSION'] ?? '';
if ($msg->method !== 'initialize' && $sent !== '' && !in_array($sent, KK_PROTOCOLS, true)) {
    kk_error($id, -32600, 'Unsupported MCP-Protocol-Version.', 400);
}

switch ($msg->method) {
    case 'initialize':
        $wanted = $params['protocolVersion'] ?? '';
        kk_result($id, [
            'protocolVersion' => in_array($wanted, KK_PROTOCOLS, true) ? $wanted : KK_PROTOCOLS[0],
            'capabilities' => ['tools' => (object) []],
            'serverInfo' => ['name' => KK_SERVER_NAME, 'title' => 'Karmma & Kocktails',
                'version' => KK_SERVER_VERSION],
            'instructions' => 'Read-only facts about the Karmma & Kocktails restaurants in Grapevine and Dallas, '
                . 'Texas: contact details, hours and menus.',
        ]);
        break;
    case 'ping':
        kk_result($id, (object) []);
        break;
    case 'tools/list':
        kk_result($id, ['tools' => kk_tools()]);
        break;
    case 'tools/call':
        $args = isset($params['arguments']) && is_object($params['arguments']) ? (array) $params['arguments'] : [];
        kk_result($id, kk_call($id, $params['name'] ?? '', $args));
        break;
    default:
        kk_error($id, -32601, 'Method not found.');
}
