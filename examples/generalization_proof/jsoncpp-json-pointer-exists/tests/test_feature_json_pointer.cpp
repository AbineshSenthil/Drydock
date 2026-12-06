#include <cassert>
#include <iostream>
#include <json/json.h>

int main() {
  Json::Value root;
  root["user"]["name"] = "ada";
  root["user"]["a/b"] = 42;
  root["user"]["m~n"] = true;
  root["items"][0]["id"] = 10;
  root["items"][1]["id"] = 20;

  // REQ-01: empty pointer matches root
  assert(root.hasPointer("") == true);
  // REQ-02: invalid syntax without leading slash
  assert(root.hasPointer("user/name") == false);
  // REQ-03: object traversal & RFC 6901 ~1 / ~0 unescaping
  assert(root.hasPointer("/user/name") == true);
  assert(root.hasPointer("/user/missing") == false);
  assert(root.hasPointer("/user/a~1b") == true);
  assert(root.hasPointer("/user/m~0n") == true);
  assert(root.hasPointer("/user/bad~2esc") == false);
  assert(root.hasPointer("/user/trailing~") == false);
  // REQ-04: array index bounds & no leading zero
  assert(root.hasPointer("/items/0/id") == true);
  assert(root.hasPointer("/items/1/id") == true);
  assert(root.hasPointer("/items/2/id") == false);
  assert(root.hasPointer("/items/01/id") == false);
  assert(root.hasPointer("/items/-1/id") == false);
  // Leaf cannot be traversed further
  assert(root.hasPointer("/user/name/sub") == false);

  std::cout << "ALL_JSONCPP_POINTER_TESTS_PASSED\n";
  return 0;
}
